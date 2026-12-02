from .classification import classify

def assess(artifact_type: str, factors: dict, proposed: str = "LOW") -> dict:
    return classify(artifact_type, factors, proposed)
