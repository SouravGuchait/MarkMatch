from collections.abc import Sequence

class BM25Okapi:
    def __init__(
        self, corpus: Sequence[Sequence[str]], *args: object, **kwargs: object
    ) -> None: ...
    def get_scores(self, query: Sequence[str]) -> Sequence[float]: ...
