import json
import logging

import app_logging


def test_application_logs_are_structured_and_rotate(tmp_path, monkeypatch):
    monkeypatch.setattr(app_logging, "MAX_LOG_BYTES", 128)
    root_logger = logging.getLogger()
    previous_level = root_logger.level
    log_path = app_logging.configure_application_logging(tmp_path)
    assert log_path is not None
    handler = next(
        item for item in root_logger.handlers
        if getattr(item, "_hvac_duct_dx_handler", False)
    )
    initial_handler_count = len(root_logger.handlers)

    try:
        logger = logging.getLogger("hvac-duct-dx.logging-test")
        try:
            raise RuntimeError("test exception")
        except RuntimeError:
            logger.exception("Project save failed")
        logger.warning("Second structured event")
        handler.flush()

        assert app_logging.configure_application_logging(tmp_path) == log_path
        assert len(root_logger.handlers) == initial_handler_count

        current = [json.loads(line) for line in log_path.read_text().splitlines()]
        rotated_path = log_path.with_name(f"{log_path.name}.1")
        rotated = [json.loads(line) for line in rotated_path.read_text().splitlines()]
        records = [*rotated, *current]
        assert {record["message"] for record in records} == {
            "Project save failed", "Second structured event",
        }
        assert all(record["timestamp_utc"].endswith("+00:00") for record in records)
        assert all(record["logger"] == "hvac-duct-dx.logging-test" for record in records)
        assert any("RuntimeError: test exception" in record["exception"] for record in records)
    finally:
        root_logger.removeHandler(handler)
        handler.close()
        root_logger.setLevel(previous_level)
