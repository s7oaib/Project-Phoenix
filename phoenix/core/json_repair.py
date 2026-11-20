"""Bracket repair for small-model JSON, shared by the site designer and the planner."""


def close_brackets(text: str, *, close_string: bool = True) -> str:
    """Fix the bracket slips qwen3.5:4b makes: a dropped final }, or a } where ]}
    belongs. A closer that does not match first closes whatever is still open.

    With ``close_string=False`` text cut inside a string is refused (ValueError)
    instead of having the string closed for it."""
    out: list[str] = []
    stack: list[str] = []
    in_str = escaped = False
    for ch in text:
        if in_str:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
            out.append(ch)
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
            out.append(ch)
        elif ch in "}]":
            while stack and stack[-1] != ch:
                out.append(stack.pop())
            if stack:
                stack.pop()
                out.append(ch)  # a stray closer with nothing open is dropped
        else:
            out.append(ch)
    if in_str and not close_string:
        raise ValueError("JSON text ends inside a string")
    return "".join(out) + ('"' if in_str else "") + "".join(reversed(stack))
