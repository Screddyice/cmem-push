"""cmem-push: commands that take a change from a branch to production."""


class CmemError(Exception):
    """A command could not go on. exit_code follows the contract: 2 usage or config, 3 blocked."""

    def __init__(self, message: str, exit_code: int = 3):
        super().__init__(message)
        self.exit_code = exit_code
