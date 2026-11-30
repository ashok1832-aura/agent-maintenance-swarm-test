"""Run a Fiddler experiment over the ground-truth dataset against the deployed agent (Layer 2).
See common/README.md § "Layer 2 — Evaluation".

    python -m common.evaluation.providers.fiddler.run_experiment [path/to/local.csv]
"""

from __future__ import annotations

import sys
from typing import Any

from dotenv import load_dotenv

from common.evaluation.providers.fiddler.dataset_loader import detect_columns, load_dataframe
from common.evaluation.providers.fiddler.evaluators import build_evaluator_list
from common.evaluation.providers.fiddler.invoke_agent import invoke_agent_with_context, make_agent_client
from common.observability.providers.fiddler.setup_observability import provision_fiddler_entities, scrub_secret
from common.shared.config import get_config
from common.shared.log_helper import get_logger

logger = get_logger(__name__)


def main() -> int:
    load_dotenv()
    cfg = get_config()
    if not (cfg.fiddler_url and cfg.fiddler_token and cfg.agent_name):
        logger.error("FIDDLER_URL, FIDDLER_TOKEN and AGENT_NAME are required for evaluation.")
        return 1
    try:  # the same Project + Application the runtime traces to
        application_id = provision_fiddler_entities(
            fiddler_url=cfg.fiddler_url, fiddler_token=cfg.fiddler_token, agent_name=cfg.agent_name,
            override_id=cfg.fiddler_tracing_application_id,
        )
    except Exception as exc:
        logger.error("❌ Fiddler entity provisioning failed: %s", scrub_secret(exc, cfg.fiddler_token))
        return 1

    from fiddler_evals import Dataset, evaluate

    df, stem = load_dataframe()
    question_col, expected_col = detect_columns(list(df.columns))
    logger.info("🔎 Dataset '%s': %d rows (question=%s, expected=%s)", stem, len(df), question_col, expected_col)

    dataset = Dataset.get_or_create(
        name=f"{cfg.agent_name}-{stem}", application_id=application_id, description=f"Ground-truth dataset '{stem}'.",
    )
    if not list(dataset.get_items()):
        expected_cols = [expected_col] if expected_col else []
        dataset.insert_from_pandas(
            df, input_columns=[question_col], expected_output_columns=expected_cols or None,
            metadata_columns=[c for c in df.columns if c not in [question_col, *expected_cols]] or None,
        )
        logger.info("Inserted %d items into dataset %s.", len(df), dataset.name)

    client = make_agent_client(cfg.agentcore_runtime_endpoint, cfg.agentcore_runtime_arn, cfg.aws_region)

    def task(inputs: dict[str, Any], extras: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG001
        answer, retrieved_documents = invoke_agent_with_context(inputs[question_col], client)
        return {"answer": answer, "retrieved_documents": retrieved_documents}

    result = evaluate(
        dataset=dataset,
        task=task,
        evaluators=build_evaluator_list(cfg, question_col, expected_col),
        name_prefix=f"{cfg.agent_name}-experiment",
        # Top-level, not per evaluator: each key is routed to whichever judge's score() accepts it.
        score_fn_kwargs_mapping={
            "user_query": lambda x: x["inputs"][question_col],
            "prompt": lambda x: x["inputs"][question_col],
            "response": "answer",
            "rag_response": "answer",
            "retrieved_documents": "retrieved_documents",
        },
        max_workers=1,
    )

    logger.info("✅ Experiment: %s (id=%s)", result.experiment.name, result.experiment.id)
    for scored in result.results:
        for score in scored.scores:
            logger.info("  item=%s %s=%s status=%s", scored.experiment_item.dataset_item_id, score.name,
                        score.value if score.value is not None else score.label, score.status)
    return 0


if __name__ == "__main__":
    sys.exit(main())
