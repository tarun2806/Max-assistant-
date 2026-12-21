import requests
import time

# Global cache to prevent repeated API calls
_location_cache = None
_last_fetch = 0

def get_current_location():
    """
    Fetches the current location with caching to ensure high performance.
    """
    global _location_cache, _last_fetch
    
    # 30-minute cache
    if _location_cache and (time.time() - _last_fetch < 1800):
        return _location_cache

    try:
        response = requests.get("http://ip-api.com/json/", timeout=3) # Faster timeout
        data = response.json()
        
        if data.get("status") == "success":
            _location_cache = {
                "city": data.get("city"),
                "region": data.get("regionName"),
                "country": data.get("country"),
                "lat": data.get("lat"),
                "lon": data.get("lon"),
                "isp": data.get("isp"),
                "display": f"{data.get('city')}, {data.get('country')}"
            }
            _last_fetch = time.time()
            return _location_cache
    except Exception as e:
        print(f"Location Fetch Error: {e}")
        
    if _location_cache:
        return _location_cache

    return {
        "city": "Unknown",
        "country": "Unknown",
        "display": "Location Offline"
    }
