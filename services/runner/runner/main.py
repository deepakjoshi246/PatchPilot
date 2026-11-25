from fastapi import FastAPI

app = FastAPI(title="PatchPilot Runner", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str | bool]:
    return {
        "status": "ok",
        "execution_enabled": False,
        "detail": "isolated execution is unavailable; host execution fallback is disabled",
    }
