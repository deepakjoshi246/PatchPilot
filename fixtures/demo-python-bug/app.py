def normalize_name(name: str) -> str:
    if not name:
        raise ValueError("name is required")
    return name.strip().title()
