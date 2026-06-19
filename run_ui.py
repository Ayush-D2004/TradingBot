import uvicorn
import structlog

logger = structlog.get_logger(__name__)

def main():
    logger.info("starting_management_ui", port=8000)
    uvicorn.run("quantbot.api.main:app", host="127.0.0.1", port=8000, reload=True)

if __name__ == "__main__":
    main()
