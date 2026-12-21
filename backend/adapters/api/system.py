from fastapi import APIRouter
import psutil
import os
from adapters.api.location_utils import get_current_location

router = APIRouter(prefix="/system", tags=["system"])

@router.get("/location")
async def get_location():
    return get_current_location()

@router.get("/stats")
async def get_system_stats():
    # Get top 5 processes by CPU usage
    processes = []
    try:
        for proc in sorted(psutil.process_iter(['name', 'cpu_percent', 'memory_percent']), 
                          key=lambda x: x.info['cpu_percent'] if x.info['cpu_percent'] is not None else 0.0, 
                          reverse=True)[:5]:
            processes.append({
                "name": proc.info['name'] or "Unknown",
                "cpu": proc.info['cpu_percent'] if proc.info['cpu_percent'] is not None else 0.0,
                "mem": round(proc.info['memory_percent'], 1) if proc.info['memory_percent'] is not None else 0.0
            })
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        pass

    return {
        "cpu": psutil.cpu_percent(interval=None),
        "ram": psutil.virtual_memory().percent,
        "disk": psutil.disk_usage('/').percent,
        "processes": len(psutil.pids()),
        "uptime": os.popen("uptime").read().split(',')[0].strip(),
        "top_processes": processes
    }

@router.get("/health")
async def get_health():
    # Placeholder for health check
    return {
        "status": "online"
    }
