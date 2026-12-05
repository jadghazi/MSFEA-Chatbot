"""Command-line ingestion and grounded-answer entry point.

The module name comes from the original walking skeleton. It now uses the
production source rebuild, citations, refusal threshold and guarded generation.

Usage:
    python -m msfea_bot.skeleton init-index    # populate a new, empty store
    python -m msfea_bot.skeleton ingest        # (re)build the vector store
    python -m msfea_bot.skeleton "<question>"  # retrieve + answer
"""

from __future__ import annotations

import sys

from msfea_bot.curation.migrations import migrate as migrate_curation
from msfea_bot.curation.service import curated_chunks
from msfea_bot.ingestion.chunking import chunk_normalized_dir
from msfea_bot.retrieval.store import (
    index_chunks,
    index_is_ready,
    indexed_generation,
    initialize_schema,
)


def ingest(*, only_if_empty: bool = False) -> int:
    """(Re)build the vector store from the normalized KB + admin-curated answers."""
    migrate_curation()
    if only_if_empty:
        initialize_schema()
        if index_is_ready():
            print("Knowledge index is already ready.")
            return 0
    generation = indexed_generation()
    chunks = chunk_normalized_dir() + curated_chunks()
    count = index_chunks(chunks, expected_generation=generation, only_if_empty=only_if_empty)
    if only_if_empty and not count:
        if not index_is_ready():
            raise RuntimeError("The existing knowledge index needs review before an explicit ingest.")
        print("Knowledge index is already ready.")
        return 0
    print(f"Indexed {count} chunks into the vector store.")
    return count


def answer(question: str) -> None:
    """Run guarded generation and print the answer (or graceful refusal)."""
    from msfea_bot.generation import generate_answer

    result = generate_answer(question)
    if result.refused:
        print("Refused / escalated:")
        print("  " + result.text)
    else:
        print("Answer:")
        print("  " + result.text)
        print("\nSources:")
        for citation in result.citations:
            print("  - " + citation)
    print(f"\n[{result.disclaimer}]")


def main() -> None:
    args = sys.argv[1:]
    if not args:
        print('Usage: python -m msfea_bot.skeleton init-index | ingest | "<question>"')
        return
    if args[0] == "ingest":
        ingest()
        return
    if args[0] == "init-index":
        ingest(only_if_empty=True)
        return
    answer(" ".join(args))


if __name__ == "__main__":
    main()
