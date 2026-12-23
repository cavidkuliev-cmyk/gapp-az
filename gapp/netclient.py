"""HTTP-клиент сборщика: честный User-Agent GappBot и, если задано, отдельный путь для некоторых сайтов.

GAPP_FETCH_PROXY="oxu.az=http://1.2.3.4:8888" отправляет запросы к oxu.az (и его
поддоменам) через указанный сервер. Остальные сайты запрашиваются напрямую.
"""
import httpx

from . import config


def proxy_mounts(proxies: dict[str, str] | None = None) -> dict[str, httpx.HTTPTransport]:
    proxies = config.FETCH_PROXIES if proxies is None else proxies
    mounts = {}
    for host, proxy in proxies.items():
        transport = httpx.HTTPTransport(proxy=proxy)
        mounts[f"all://{host}"] = transport
        mounts[f"all://*.{host}"] = transport
    return mounts


def make_client(timeout: float = 20, proxies: dict[str, str] | None = None) -> httpx.Client:
    return httpx.Client(headers={"User-Agent": config.USER_AGENT}, timeout=timeout,
                        follow_redirects=True, mounts=proxy_mounts(proxies))
