import random
import sys

# Desktop platform tokens Chrome sends in its user-agent, keyed by sys.platform prefix.
_PLATFORMS = {
    "darwin": "Macintosh; Intel Mac OS X 10_15_7",
    "win": "Windows NT 10.0; Win64; x64",
    "linux": "X11; Linux x86_64",
}
_MAJOR_VERSIONS = range(130, 143)
_BUILDS = range(6700, 7500)
_PATCHES = range(0, 250)


def _platform_token(platform: str) -> str:
    for prefix, token in _PLATFORMS.items():
        if platform.startswith(prefix):
            return token
    return _PLATFORMS["linux"]


def random_chrome_user_agent(rng: random.Random | None = None, platform: str = sys.platform) -> str:
    """A desktop Chrome user-agent with a random full version, for the host's platform."""
    rng = rng or random.SystemRandom()
    version = f"{rng.choice(_MAJOR_VERSIONS)}.0.{rng.choice(_BUILDS)}.{rng.choice(_PATCHES)}"
    return (
        f"Mozilla/5.0 ({_platform_token(platform)}) AppleWebKit/537.36 "
        f"(KHTML, like Gecko) Chrome/{version} Safari/537.36"
    )


class UserAgentRotator:
    """Hands out a new user-agent per browser launch, never the same one twice in a row."""

    def __init__(self, rng: random.Random | None = None, platform: str = sys.platform) -> None:
        self._rng = rng
        self._platform = platform
        self._last: str | None = None

    def next(self) -> str:
        while True:
            user_agent = random_chrome_user_agent(self._rng, self._platform)
            if user_agent != self._last:
                self._last = user_agent
                return user_agent
