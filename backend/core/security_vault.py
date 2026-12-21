import os
import base64
import logging
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from core.config import MEMORY_DIR

logger = logging.getLogger("SECURITY_VAULT")

class SecureMemoryVault:
    """
    MAX OS v4.0 Secure Memory Vault
    Responsibility: Encryption for sensitive long-term facts.
    Key Strategy: Anchored local key file (never cwd-relative).
    """
    def __init__(self, key_path: str = str(MEMORY_DIR / ".vault_key")):
        self.key_path = key_path
        self.fernet = None
        self._initialize_vault()

    def _initialize_vault(self):
        """Ensures a local encryption key exists or generates one."""
        try:
            # 1. Check Environment Variable (Priority)
            env_key = os.getenv("MAX_MEMORY_KEY")
            if env_key:
                self.fernet = Fernet(env_key.encode())
                logger.info("🔐 Vault: Unlocked via Environment Key.")
                return

            # 2. Check Local Key File (Fallback)
            if os.path.exists(self.key_path):
                with open(self.key_path, "rb") as f:
                    key = f.read()
            else:
                # Generate a fresh key
                key = Fernet.generate_key()
                # Ensure the directory exists
                os.makedirs(os.path.dirname(self.key_path), exist_ok=True)
                with open(self.key_path, "wb") as f:
                    f.write(key)
                # Set strict file permissions (Linux/macOS)
                os.chmod(self.key_path, 0o600)
                logger.info("🔐 Vault: Fresh security key generated and locked.")

            self.fernet = Fernet(key)
            logger.info("✅ Vault: Cryptographic link established.")
        except Exception as e:
            logger.error(f"❌ Vault Initialization Failed: {e}")

    def encrypt(self, data: str) -> str:
        """Encrypts a string into an AES-256 base64 blob."""
        if not self.fernet or not data:
            return data
        
        try:
            return self.fernet.encrypt(data.encode()).decode()
        except Exception as e:
            logger.error(f"❌ Vault Encryption Error: {e}")
            return data

    def decrypt(self, encrypted_data: str) -> str:
        """Decrypts an AES-256 blob back to plain text."""
        if not self.fernet or not encrypted_data:
            return encrypted_data
            
        try:
            # Check if it looks like an encrypted blob (starts with gAAAA)
            if not encrypted_data.startswith("gAAAA"):
                return encrypted_data # Likely already decrypted/plain
                
            return self.fernet.decrypt(encrypted_data.encode()).decode()
        except Exception as e:
            # If decryption fails, it might be plain text from before encryption was enabled
            logger.debug(f"⚠️ Vault: Decryption skipped (fallback to raw): {e}")
            return encrypted_data

    # Helper for batch JSON processing
    def encrypt_fields(self, data: dict, sensitive_keys: list) -> dict:
        """Recursively encrypts specific keys in a dictionary."""
        for key, value in data.items():
            if key in sensitive_keys and isinstance(value, str):
                data[key] = self.encrypt(value)
            elif isinstance(value, dict):
                data[key] = self.encrypt_fields(value, sensitive_keys)
            elif isinstance(value, list):
                data[key] = [self.encrypt(i) if isinstance(i, str) and key in sensitive_keys else i for i in value]
        return data

    def decrypt_fields(self, data: dict, sensitive_keys: list) -> dict:
        """Recursively decrypts specific keys in a dictionary."""
        for key, value in data.items():
            if key in sensitive_keys and isinstance(value, str):
                data[key] = self.decrypt(value)
            elif isinstance(value, dict):
                data[key] = self.decrypt_fields(value, sensitive_keys)
            elif isinstance(value, list):
                data[key] = [self.decrypt(i) if isinstance(i, str) and key in sensitive_keys else i for i in value]
        return data
