"""Allow explicit `python -m src.rag` invocation without import-time effects."""

if __name__ == "__main__":
    from src.rag.ingest import main

    main()
