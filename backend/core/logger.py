import logging
import json
import os
import time
from logging.handlers import RotatingFileHandler
from datetime import datetime

class JsonFormatter(logging.Formatter):
    """
    Formats logs as JSON for structured ingestion.
    """
    def format(self, record):
        log_record = {
            "timestamp": datetime.fromtimestamp(record.created).isoformat(),
            "level": record.levelname,
            "agent": record.name,
            "message": record.getMessage(),
            "file": record.filename,
            "line": record.lineno,
            "module": record.module
        }
        
        # Add correlation ID if present in extra
        if hasattr(record, "request_id"):
            log_record["request_id"] = record.request_id
            
        return json.dumps(log_record)

def setup_logger(name: str, log_dir: str = "logs"):
    """
    Configures a structured JSON logger with rotation.
    """
    os.makedirs(log_dir, exist_ok=True)
    
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    logger.propagate = False # Prevent double logging
    
    # 1. Console Handler (Human Friendly)
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    ))
    logger.addHandler(console_handler)
    
    # 2. File Handler (JSON Structured)
    log_file = os.path.join(log_dir, f"{name.lower()}.json.log")
    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=5 * 1024 * 1024, # 5MB limit
        backupCount=3 # Keep 3 backups
    )
    file_handler.setFormatter(JsonFormatter())
    logger.addHandler(file_handler)
    
    return logger

class AgentLogger:
    """
    Helper for agents to log with correlation context.
    Usage: self.log.info("Message", request_id="123")
    """
    def __init__(self, name: str):
        self.logger = setup_logger(name)
        
    def info(self, msg: str, request_id: str = None):
        extra = {"request_id": request_id} if request_id else {}
        self.logger.info(msg, extra=extra)

    def warning(self, msg: str, request_id: str = None):
        extra = {"request_id": request_id} if request_id else {}
        self.logger.warning(msg, extra=extra)

    def error(self, msg: str, request_id: str = None):
        extra = {"request_id": request_id} if request_id else {}
        self.logger.error(msg, extra=extra)

    def debug(self, msg: str, request_id: str = None):
        extra = {"request_id": request_id} if request_id else {}
        self.logger.debug(msg, extra=extra)
