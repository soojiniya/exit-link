from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path

from exit_link.evacuation.models import ScenarioDefinition
from exit_link.topology.models import Building, CommunicationTopology

# Building profiles and the packaged data files each one reads. "3f" is the
# verified 3-floor version and stays the default whenever no profile is given.
DEFAULT_PROFILE = "3f"
PROFILES = {
    "3f": {"building": "building.json", "communication": "communication.json"},
    "10f": {"building": "building_10f.json", "communication": "communication_10f.json"},
}


# Synthetic disaster-scenario inputs per profile (movement hazards for evacuation
# planning; they never change the communication topology).
SCENARIOS = {"3f": "disaster_scenario.json", "10f": "disaster_scenario_10f.json"}


class UnknownProfileError(ValueError):
    """The requested building profile is not one of PROFILES."""


class ProfileDataUnavailableError(FileNotFoundError):
    """The profile is known but its packaged data file is not present."""


def resolve_profile(profile: str | None = None) -> str:
    if profile is None:
        return DEFAULT_PROFILE
    if not isinstance(profile, str) or profile not in PROFILES:
        known = ", ".join(sorted(PROFILES))
        raise UnknownProfileError(f"Unknown building profile {profile!r}; expected one of: {known}")
    return profile


def profile_data_files(profile: str | None = None) -> dict[str, str]:
    return dict(PROFILES[resolve_profile(profile)])


def _data_root() -> Traversable:
    return files("exit_link").joinpath("data", "simulation")


def _read(kind: str, path: Path | None, profile: str | None) -> str:
    if path is not None:
        if profile is not None:
            raise ValueError("Pass either an explicit path or a profile, not both")
        return path.read_text(encoding="utf-8")
    resolved = resolve_profile(profile)
    name = SCENARIOS[resolved] if kind == "scenario" else PROFILES[resolved][kind]
    resource = _data_root().joinpath(name)
    if not resource.is_file():
        raise ProfileDataUnavailableError(f"Building profile {resolved!r} has no {kind} data file ({name})")
    return resource.read_text(encoding="utf-8")


def load_building(path: Path | None = None, profile: str | None = None) -> Building:
    return Building.model_validate_json(_read("building", path, profile))


def load_communication(path: Path | None = None, profile: str | None = None) -> CommunicationTopology:
    return CommunicationTopology.model_validate_json(_read("communication", path, profile))


def load_scenario(path: Path | None = None, profile: str | None = None) -> ScenarioDefinition:
    return ScenarioDefinition.model_validate_json(_read("scenario", path, profile))


def validate_locations(building: Building, topology: CommunicationTopology) -> None:
    places = {node.id for node in building.nodes}
    for node in topology.nodes:
        if node.location_id not in places:
            raise ValueError(f"Unknown building location: {node.location_id}")
