OFF_VALUES = {"false", "0", "no", "off"}
ON_VALUES = {"true", "1", "yes", "on"}


def flag_default_off(value) -> bool:
    if value is None:
        return False
    return str(value).strip().lower() in ON_VALUES


def flag_default_on(value) -> bool:
    if value is None:
        return True
    return str(value).strip().lower() not in OFF_VALUES
