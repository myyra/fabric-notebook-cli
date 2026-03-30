from __future__ import annotations

class FilePersistence:
    def __init__(self, location: str) -> None: ...

class PersistedTokenCache:
    def __init__(self, persistence: object) -> None: ...
