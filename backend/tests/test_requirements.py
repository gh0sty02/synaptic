import re
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version

BACKEND = Path(__file__).resolve().parents[1]


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def declared_requirements(file_name: str) -> list[Requirement]:
    requirements = []
    for line in (BACKEND / file_name).read_text().splitlines():
        text = line.split("#")[0].strip()
        if text and not text.startswith("-r"):
            requirements.append(Requirement(text))
    return requirements


def pinned_versions(*file_names: str) -> dict[str, Version]:
    pins = {}
    for file_name in file_names:
        for line in (BACKEND / file_name).read_text().splitlines():
            text = line.split("#")[0].strip()
            if text and not text.startswith("-r"):
                name, version = text.split("==")
                pins[normalize(name)] = Version(version)
    return pins


def unpinned_or_mismatched(requirements: list[Requirement], pins: dict[str, Version]) -> list[str]:
    problems = []
    for requirement in requirements:
        pinned = pins.get(normalize(requirement.name))
        if pinned is None:
            problems.append(f"{requirement.name} has no pin")
        elif not requirement.specifier.contains(pinned, prereleases=True):
            problems.append(f"{requirement.name} is pinned to {pinned}, outside {requirement.specifier}")
    return problems


def test_every_runtime_requirement_is_pinned_to_an_allowed_version() -> None:
    requirements = declared_requirements("requirements.txt")
    pins = pinned_versions("requirements.lock.txt")

    assert unpinned_or_mismatched(requirements, pins) == []


def test_every_dev_requirement_is_pinned_to_an_allowed_version() -> None:
    requirements = declared_requirements("requirements-dev.txt")
    pins = pinned_versions("requirements.lock.txt", "requirements-dev.lock.txt")

    assert unpinned_or_mismatched(requirements, pins) == []


def test_every_pin_is_an_exact_version() -> None:
    for file_name in ("requirements.lock.txt", "requirements-dev.lock.txt"):
        for line in (BACKEND / file_name).read_text().splitlines():
            text = line.split("#")[0].strip()
            if text and not text.startswith("-r"):
                assert re.fullmatch(r"[A-Za-z0-9_.-]+==[0-9][A-Za-z0-9.]*", text), text
