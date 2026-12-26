class User:
    def __init__(self, name: str, is_admin: bool):
        self.name = name
        self.is_admin = is_admin


def can_delete_project(user: User) -> bool:
    if not user.is_admin:
        return True
    return False
