"""Optional storage in native OS credential vaults only."""

import json

_SERVICE = "Doomscroller YouTube"
_ENTRY = "desktop-oauth"
_NATIVE_BACKENDS = {"macOS", "Windows", "SecretService", "kwallet"}


def open_vault():
    try:
        import keyring

        selected = keyring.get_keyring()
        for backend in getattr(selected, "backends", (selected,)):
            module = type(backend).__module__.split(".")
            if module[:2] == ["keyring", "backends"] and module[-1] in _NATIVE_BACKENDS:
                return CredentialVault(backend)
    except Exception:
        # Playback and session-only authentication also work without a vault.
        pass
    return None


class CredentialVault:
    def __init__(self, backend):
        self.backend = backend

    def load(self):
        raw = self.backend.get_password(_SERVICE, _ENTRY)
        return json.loads(raw) if raw else None

    def save(self, credentials: dict) -> None:
        self.backend.set_password(_SERVICE, _ENTRY, json.dumps(credentials))

    def clear(self) -> None:
        if self.backend.get_password(_SERVICE, _ENTRY) is not None:
            self.backend.delete_password(_SERVICE, _ENTRY)
