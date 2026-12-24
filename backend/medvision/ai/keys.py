"""The Groq API key lives in the operating system's credential store, never in the archive or a file."""
import os
import re

from ..archive import ImagingError

SERVICE, ACCOUNT, VARIABLE = "MedVision", "groq-api-key", "GROQ_API_KEY"


class Keys:
    def store(self):
        import keyring
        return keyring

    def saved(self):
        try:
            return self.store().get_password(SERVICE, ACCOUNT)
        except Exception:  # No credential store on this system.
            return None

    def get(self):
        return self.saved() or os.environ.get(VARIABLE) or None

    def source(self):
        """Where the key comes from. The key itself is never returned to the interface."""
        return "saved" if self.saved() else "environment" if os.environ.get(VARIABLE) else None

    def save(self, key):
        key = key.strip()
        if not re.fullmatch(r"[\x21-\x7e]{20,256}", key):
            raise ImagingError("That does not look like a Groq API key.")
        try:
            self.store().set_password(SERVICE, ACCOUNT, key)
        except Exception as exc:
            raise ImagingError(f"This computer's credential store is not available. Set the {VARIABLE} environment variable instead.") from exc

    def delete(self):
        if self.saved():
            self.store().delete_password(SERVICE, ACCOUNT)
