"""Role-Based Access Control (RBAC) and Unix-style resource permission helpers.

Supports:
- Roles: "admin" (level 3), "user" (level 2), "guest" (level 1)
- Permission strings:
    - Full 9-char Unix notation: "rwxr-xr--"  (owner / user-group / guest-other)
    - Shorthand 3-char owner notation: "rwx"  -> expanded to "rwxr-x---"
    - Octal 3-digit notation: "755"           -> converted to "rwxr-xr-x"
"""

from __future__ import annotations

import posixpath
import re

MAX_RESOURCE_LENGTH = 256

VALID_ROLES: dict[str, int] = {
    "guest": 1,
    "user": 2,
    "admin": 3,
}

# Maps OS action verbs from Aya (File), Layan (CPU/IPC), Habiba (Memory), Youmna (I/O)
# to standard Unix permission bits: "r" (read), "w" (write), "x" (execute/control).
ACTION_TO_BIT: dict[str, str] = {
    # Read operations
    "read": "r",
    "r": "r",
    "view": "r",
    "list": "r",
    "ls": "r",
    "copy": "r",
    "inspect": "r",
    "inspect_all": "r",
    "stat": "r",
    # Write / mutate operations
    "write": "w",
    "w": "w",
    "create": "w",
    "edit": "w",
    "modify": "w",
    "append": "w",
    "rename": "w",
    "move": "w",
    "delete": "w",
    "remove": "w",
    "mkdir": "w",
    "free_all": "w",
    # Execute / system control operations
    "execute": "x",
    "exec": "x",
    "run": "x",
    "x": "x",
    "access": "x",
    "kill": "x",
    "priority": "x",
    "mount": "x",
    "unmount": "x",
    "reset": "x",
    "clear": "x",
    "halt": "x",
    "reboot": "x",
    "lock": "x",
    "unlock": "x",
    "shutdown": "x",
}

# Actions on kernel subsystems that require admin unless explicitly delegated
ADMIN_ONLY_KERNEL_ACTIONS: dict[str, set[str]] = {
    "memory": {"clear", "reset", "inspect_all", "free_all"},
    "cpu": {"kill", "priority", "halt", "reboot"},
    "process": {"kill", "priority"},
    "ipc": {"clear", "inspect_all"},
    "io": {"mount", "unmount", "reset", "lock"},
    "system": {"write", "create", "delete", "modify", "reset", "shutdown"},
}


def normalize_resource_path(resource: str) -> str:
    """Normalize virtual file paths and resource names consistently.

    Resolves '..' and '.' segments on absolute paths to prevent path-traversal
    tricks (e.g., '/home/x/../../system/config.sys' -> '/system/config.sys').
    """
    if not isinstance(resource, str) or not resource.strip():
        raise ValueError("Please enter a valid resource name or path.")
    if "\x00" in resource:
        raise ValueError("Resource names cannot contain null characters.")
    cleaned = resource.strip().replace("\\", "/")
    if len(cleaned) > MAX_RESOURCE_LENGTH:
        raise ValueError(f"Resource name is too long (maximum {MAX_RESOURCE_LENGTH} characters).")

    if cleaned.startswith("/"):
        norm = posixpath.normpath(cleaned)
        # Collapse POSIX '//' edge case to single leading slash
        if norm.startswith("//"):
            norm = "/" + norm.lstrip("/")
        if len(norm) > 1 and norm.endswith("/"):
            norm = norm[:-1]
        return norm

    if ".." in cleaned.split("/"):
        raise ValueError("Relative path navigation ('..') is not allowed in resource names.")
    while "//" in cleaned:
        cleaned = cleaned.replace("//", "/")
    if len(cleaned) > 1 and cleaned.endswith("/"):
        cleaned = cleaned[:-1]
    return cleaned


def parent_path(resource: str) -> str | None:
    """Return the parent directory of a virtual path, or None if at root/non-path."""
    norm = normalize_resource_path(resource)
    if "/" not in norm or norm == "/":
        return None
    idx = norm.rfind("/")
    if idx == 0:
        return "/"
    return norm[:idx]


def _octal_digit_to_triad(digit: str) -> str:
    val = int(digit)
    return (
        ("r" if val & 4 else "-")
        + ("w" if val & 2 else "-")
        + ("x" if val & 1 else "-")
    )


def normalize_permissions(perm: str) -> str:
    """Normalize 'rwx', octal ('755'), or 9-char Unix ('rwxr-xr--') into 9-char format."""
    if not isinstance(perm, str) or not perm.strip():
        raise ValueError("Permissions string cannot be empty.")
    raw = perm.strip().lower()

    # 3-digit octal, e.g., "755" or "640"
    if re.fullmatch(r"[0-7]{3}", raw):
        return "".join(_octal_digit_to_triad(ch) for ch in raw)

    # 9-char full Unix string, e.g., "rwxr-xr--"
    if re.fullmatch(r"([r-][w-][x-]){3}", raw):
        return raw

    # Shorthand owner triad or subset like "rwx", "rw-", "r--", "rw", "r"
    if re.fullmatch(r"[rwx-]{1,3}", raw):
        if len(raw) == 3 and all(
            c in allowed for c, allowed in zip(raw, [("r", "-"), ("w", "-"), ("x", "-")])
        ):
            owner_triad = raw
        else:
            owner_triad = (
                ("r" if "r" in raw else "-")
                + ("w" if "w" in raw else "-")
                + ("x" if "x" in raw else "-")
            )
        # Default group (standard users) get read/execute if owner has them; guests get none
        group_triad = (
            ("r" if owner_triad[0] == "r" else "-")
            + "-"
            + ("x" if owner_triad[2] == "x" else "-")
        )
        return owner_triad + group_triad + "---"

    raise ValueError(
        f"Invalid permissions format '{perm}'. "
        "Use 9-char Unix ('rwxr-xr--'), 3-char ('rwx'), or octal ('755')."
    )


def permissions_to_octal(perm_9: str) -> str:
    """Convert normalized 9-char permission string into 3-digit octal (e.g. '750')."""
    norm = normalize_permissions(perm_9)
    digits = []
    for start in (0, 3, 6):
        triad = norm[start : start + 3]
        val = (4 if triad[0] == "r" else 0) + (2 if triad[1] == "w" else 0) + (1 if triad[2] == "x" else 0)
        digits.append(str(val))
    return "".join(digits)


def check_triad_allows(perm_9: str, *, is_owner: bool, role: str, action: str) -> bool:
    """Check whether a normalized 9-char permission string permits `action`."""
    if role == "admin":
        return True

    bit = ACTION_TO_BIT.get(action.lower().strip())
    if bit is None:
        return False

    if is_owner:
        triad = perm_9[0:3]
    elif role == "user":
        triad = perm_9[3:6]
    else:
        triad = perm_9[6:9]

    return bit in triad


def role_satisfies(user_role: str, required_role: str) -> bool:
    """Return True if `user_role` meets or exceeds `required_role`."""
    if required_role not in VALID_ROLES:
        raise ValueError(f"Unknown required role '{required_role}'. Valid roles: {list(VALID_ROLES)}")
    return VALID_ROLES.get(user_role, 0) >= VALID_ROLES[required_role]
