OFF_VALUES = {"false", "0", "no", "off"}


def flag_default_on(value) -> bool:
    if value is None:
        return True
    return str(value).strip().lower() not in OFF_VALUES
