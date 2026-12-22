import hmac
import time
from collections import defaultdict
from fastapi import Header, HTTPException, Request, status
from kb.config import getcfg


class _AdminRateLimiter:
    def __init__(self, limit: int = 30, window: int = 60, max_ips: int = 10000):
        self.limit = limit
        self.window = window
        self.max_ips = max_ips
        self.history: dict[str, list[float]] = defaultdict(list)

    async def __call__(self, req: Request) -> None:
        ip = req.client.host if req.client else "unknown"
        now = time.time()
        start = now - self.window
        if len(self.history) >= self.max_ips and ip not in self.history:
            stale = [k for k, ts in self.history.items() if not ts or ts[-1] <= start]
            for k in stale:
                self.history.pop(k, None)
            if len(self.history) >= self.max_ips:
                self.history.clear()
        reqs = [t for t in self.history.get(ip, []) if t > start]
        if len(reqs) >= self.limit:
            retry = int(self.window - (now - reqs[0])) + 1
            self.history[ip] = reqs
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Слишком много запросов. Повторите через {retry} сек.",
                headers={"Retry-After": str(max(retry, 1))},
            )
        reqs.append(now)
        self.history[ip] = reqs


_admin_limiter = _AdminRateLimiter(limit=60, window=60)


async def veradm(
    req: Request,
    key: str = Header(..., alias="X-Admin-Key", description="Секретный ключ администратора"),
) -> str:
    await _admin_limiter(req)
    cfg = getcfg()
    if not hmac.compare_digest(key.encode("utf-8"), cfg.admin_api_key.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Доступ запрещен: неверный административный ключ",
        )
    return key
