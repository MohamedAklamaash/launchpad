class PolicyRefreshRequiredError(ValueError):
    def __init__(self, message, denied_actions=None):
        super().__init__(message)
        self.denied_actions = denied_actions or []
