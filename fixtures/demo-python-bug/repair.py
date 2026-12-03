def normalize_name(name: str) -> str:
    stripped = name.strip()
    if not stripped:
        return ""
    return stripped.title()
