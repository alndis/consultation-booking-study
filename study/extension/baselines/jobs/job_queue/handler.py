from .storage import Result


def summarize_text(payload: str) -> Result:
    words = payload.split()
    if not words:
        raise ValueError("Text must contain at least one word")
    return {"text": " ".join(words), "words": len(words)}
