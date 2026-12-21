import os
import logging
from typing import List, Union
from core.kernel_state import kernel_state, SystemState

logger = logging.getLogger("SECURITY_SHIELD")

class SecurityManager:
    """
    MAX OS v4.0 Security Sandbox
    Enforces Strict Access Control (SAC) on File I/O and Subprocess execution.
    """
    
    ALLOWED_WRITE_ROOTS = [
        os.path.expanduser("~/Documents"),
        os.path.expanduser("~/Desktop"),
        os.path.expanduser("~/Downloads"),
        os.path.expanduser("~/Music"),
        os.path.expanduser("~/Pictures"),
        # Note: Project root is intentionally excluded from writes.
    ]
    
    ALLOWED_READ_ROOTS = ALLOWED_WRITE_ROOTS + [
        os.path.abspath(os.getcwd()) # Allow introspection of own code
    ]
    
    ALLOWED_BINARIES = {
        "open", "mdfind", "lp", "pkill", "ls", "grep", "cat", "echo"
    }

    @staticmethod
    def validate_path(path: str, operation: str = "read") -> bool:
        """
        Validates if a file path is within the allowed sandbox.
        Returns True if allowed, False if denied.
        """
        if not path: return False
        
        # 0. DIAGNOSTIC GUARD: Block all writes
        if operation != "read" and kernel_state.get_state() == SystemState.DIAGNOSTIC:
             logger.warning(f"🛡️ DIAGNOSTIC LOCK: Blocked {operation} on {path}")
             return False

        try:
            # Normalize path
            full_path = os.path.abspath(os.path.expanduser(path))
            
            # 1. Allow temporary system files (implicit)
            if full_path.startswith("/tmp") or full_path.startswith("/var/folders"):
                return True

            # 2. Select appropriate allowed roots
            allowed_roots = SecurityManager.ALLOWED_READ_ROOTS if operation == "read" else SecurityManager.ALLOWED_WRITE_ROOTS

            # 3. Check against Allowed Roots
            for allowed_root in allowed_roots:
                if full_path.startswith(allowed_root):
                    return True
            
            logger.warning(f"🛡️ Security Block: Denied {operation} access to {full_path}")
            return False
            
        except Exception as e:
            logger.error(f"❌ Security Check Error: {e}")
            return False

    @staticmethod
    def validate_command(args: Union[List[str], str]) -> bool:
        """
        Validates if a subprocess command is allowed.
        Returns True if allowed, False if denied.
        """
        if not args: return False
        
        # Handle string or list input
        if isinstance(args, str):
            parts = args.split()
        else:
            parts = args
            
        if not parts: return False
        
        binary = parts[0]
        binary_name = os.path.basename(binary)
        
        # 0. DIAGNOSTIC GUARD: Restricted execution
        if kernel_state.get_state() == SystemState.DIAGNOSTIC:
            SAFE_BINARIES = {"ls", "grep", "mdfind", "cat", "echo"}
            if binary_name not in SAFE_BINARIES:
                logger.warning(f"🛡️ DIAGNOSTIC LOCK: Blocked execution of '{binary_name}'")
                return False

        # Allow if binary name is whitelisted
        if binary_name in SecurityManager.ALLOWED_BINARIES:
            return True
        
        logger.warning(f"🛡️ Security Block: Denied execution of '{binary}'")
        return False

    @staticmethod
    def execute_safe(cmd_args: List[str], check: bool = True, capture_output: bool = True, text: bool = True):
        """
        Wrapper for subprocess.run with security validation.
        """
        import subprocess
        
        if not SecurityManager.validate_command(cmd_args):
            raise PermissionError(f"Command '{cmd_args[0]}' is restricted by MAX OS Security Policy.")
            
        return subprocess.run(cmd_args, check=check, capture_output=capture_output, text=text)

# 🔐 ENCRYPTION LAYER
try:
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    import base64
    HAS_CRYPTO = True
except ImportError:
    HAS_CRYPTO = False
    logging.getLogger("SECURITY_SHIELD").warning("⚠️ 'cryptography' lib missing. Encryption disabled.")

class EncryptionManager:
    """
    Manages At-Rest Encryption Keys.
    Strategy: Local Key File (Permission Restricted).
    """
    KEY_DIR = os.path.join(os.getcwd(), "backend", "secure")
    KEY_FILE = os.path.join(KEY_DIR, "master.key")

    def __init__(self):
        self.fernet = None
        if HAS_CRYPTO:
            self._init_storage()
            self._load_key()

    def _init_storage(self):
        if not os.path.exists(self.KEY_DIR):
            os.makedirs(self.KEY_DIR, mode=0o700) # rwx------

    def _load_key(self):
        if not os.path.exists(self.KEY_FILE):
            self._generate_new_key()
        
        try:
            with open(self.KEY_FILE, "rb") as f:
                key = f.read()
            self.fernet = Fernet(key)
        except Exception as e:
            logger.critical(f"🛑 CRITICAL: Encryption Key Corrupt! {e}")
            self.fernet = None

    def _generate_new_key(self):
        logger.info("🔑 Security: Generating new Master Key...")
        key = Fernet.generate_key()
        with open(self.KEY_FILE, "wb") as f:
            f.write(key)
        os.chmod(self.KEY_FILE, 0o600) # rw-------

    def encrypt(self, data: str) -> str:
        if not self.fernet: return data # Fail-open (or handle error)
        try:
            return self.fernet.encrypt(data.encode()).decode()
        except Exception as e:
            logger.error(f"Encryption Failed: {e}")
            return data

    def decrypt(self, token: str) -> str:
        if not self.fernet: return token
        try:
            return self.fernet.decrypt(token.encode()).decode()
        except Exception as e:
            logger.error(f"Decryption Failed: {e}")
            return "[ENCRYPTED_DATA_ERROR]"

    def rotate_key(self):
        """
        Rotates key. Backs up old key to allow data migration by MemoryAgent.
        """
        if not HAS_CRYPTO: return None
        
        # 1. Backup Old
        if os.path.exists(self.KEY_FILE):
            os.rename(self.KEY_FILE, self.KEY_FILE + ".bak")
        
        # 2. Gen New
        self._generate_new_key()
        self._load_key()
        logger.info("🔄 Security: Master Key Rotated. Old key backed up.")

encryption_manager = EncryptionManager()
