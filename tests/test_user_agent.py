import random
import re

from app.clients.user_agent import UserAgentRotator, random_chrome_user_agent

_CHROME_UA = re.compile(
    r"^Mozilla/5\.0 \(.+\) AppleWebKit/537\.36 \(KHTML, like Gecko\) "
    r"Chrome/\d+\.0\.\d+\.\d+ Safari/537\.36$"
)


def test_random_user_agent_is_a_chrome_user_agent_for_the_platform() -> None:
    mac = random_chrome_user_agent(random.Random(1), platform="darwin")
    windows = random_chrome_user_agent(random.Random(1), platform="win32")
    linux = random_chrome_user_agent(random.Random(1), platform="linux")

    assert _CHROME_UA.match(mac) and "Macintosh" in mac
    assert _CHROME_UA.match(windows) and "Windows NT 10.0" in windows
    assert _CHROME_UA.match(linux) and "X11; Linux" in linux


def test_rotator_never_repeats_the_previous_user_agent() -> None:
    rotator = UserAgentRotator(random.Random(0), platform="darwin")
    agents = [rotator.next() for _ in range(200)]

    assert all(a != b for a, b in zip(agents, agents[1:], strict=False))
    assert len(set(agents)) > 150
