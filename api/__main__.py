"""python -m api"""

import uvicorn
from dotenv import load_dotenv

from api.main import create_app

PORT = 8000

if __name__ == "__main__":
    load_dotenv()
    print(f"\n  DealLens is at http://127.0.0.1:{PORT}  (Ctrl+C to stop)\n", flush=True)
    # 127.0.0.1 keeps it on this computer only.
    uvicorn.run(create_app(), host="127.0.0.1", port=PORT, log_level="warning")
