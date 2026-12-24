
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import requests
import os
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

app = FastAPI(
    title="Local AI Platform",
    description="AI application powered by Ollama",
    version="1.0.0"
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Ollama configuration
OLLAMA_URL = os.getenv(
    "OLLAMA_URL",
    "http://localhost:11434"
)

MODEL_NAME = os.getenv(
    "MODEL_NAME",
    "qwen2.5:0.5b"
)


# Request model
class ChatRequest(BaseModel):
    question: str


# Home API
@app.get("/")
def home():
    return {
        "message": "Local AI Platform is running",
        "model": MODEL_NAME
    }


# Check Ollama connection
@app.get("/health")
def health():

    try:
        response = requests.get(
            f"{OLLAMA_URL}/api/tags",
            timeout=5
        )
        response.raise_for_status()

        return {
            "status": "connected",
            "ollama": "running",
            "model": MODEL_NAME
        }

    except requests.RequestException:
        raise HTTPException(
            status_code=503,
            detail="Ollama is not running"
        )


# AI Chat API
@app.post("/chat")
def chat(request: ChatRequest):

    try:
        response = requests.post(
            f"{OLLAMA_URL}/api/generate",
            json={
                "model": MODEL_NAME,
                "prompt": request.question,
                "stream": False
            },
            timeout=120
        )

        response.raise_for_status()

        result = response.json()

        return {
            "question": request.question,
            "answer": result["response"],
            "model": MODEL_NAME
        }

    except requests.HTTPError as e:
        error_details = e.response.text if e.response is not None else str(e)
        raise HTTPException(
            status_code=502,
            detail=f"Ollama returned an error: {error_details}"
        )

    except requests.RequestException as e:
        raise HTTPException(
            status_code=502,
            detail=f"Ollama connection error: {str(e)}"
        )
