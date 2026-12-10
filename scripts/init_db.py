"""Initialize the PostgreSQL schema for NEO — The Production RAG."""

from dotenv import load_dotenv

from app.db import init_schema


def main() -> None:
    load_dotenv()
    init_schema()
    print("Database schema initialized successfully.")


if __name__ == "__main__":
    main()
