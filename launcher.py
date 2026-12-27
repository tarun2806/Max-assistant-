import subprocess
import time
import sys
import os

def start_backend():
    print("Starting Max Assistant Backend...")
    # Allowlist only required runtime env vars (never leak unrelated shell secrets)
    allow_keys = ("PATH", "HOME", "TMPDIR", "USER", "LANG", "LC_ALL", "MAX_ACCESS_TOKEN", "MAX_MODELS_DIR", "MAX_CORS_ORIGINS", "PORT", "MAX_UI_PORT")
    env = {k: os.environ[k] for k in allow_keys if k in os.environ}
    env["PYTHONPATH"] = "backend"
    
    # Try to use python3 if python fails, but sys.executable is preferred
    python_cmd = sys.executable if sys.executable else "python3"
    return subprocess.Popen([python_cmd, "backend/main.py"], env=env)

def start_frontend():
    print("Starting Max Assistant Frontend...")
    os.chdir("frontend")
    return subprocess.Popen(["npm", "run", "dev"])

if __name__ == "__main__":
    try:
        backend_proc = start_backend()
        time.sleep(3) # Give backend a moment to start
        frontend_proc = start_frontend()
        
        print("\n🚀 Max Assistant is now running!")
        print("🌐 Backend: http://127.0.0.1:8000")
        print("💻 Frontend: Follow the Vite URL")
        print("\nPress Ctrl+C to stop both services.")
        
        backend_proc.wait()
        frontend_proc.wait()
    except KeyboardInterrupt:
        print("\nShutting down Max Assistant...")
        backend_proc.terminate()
        frontend_proc.terminate()
        sys.exit(0)
