from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Model(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, str_max_length=256, allow_inf_nan=False
    )


Name = Annotated[str, Field(min_length=1, max_length=200)]
Duration = Annotated[int, Field(ge=0, le=14400)]
Percent = Annotated[float, Field(ge=0, le=100)]
Unit = Annotated[float, Field(ge=0, le=1)]


class Track(Model):
    side: str = Field(pattern="^[A-Z]{1,2}$")
    title: Name
    duration: Duration


class RecordInput(Model):
    artist: Name
    album: Name
    year: int = Field(0, ge=0, le=2200)
    genre: str = ""
    date: str = ""
    label: str = ""
    catalog: str = ""
    country: str = ""
    color: str = ""
    size: Literal[7, 10, 12] = 12
    rpm: Literal[33, 45] = 33
    art: str = Field(
        "",
        pattern=r"^(|/api/art/[a-f0-9]{32}|https://[a-z0-9-]+\.mzstatic\.com/image/[A-Za-z0-9_./%~-]{1,420}|/solar.png|/sleeve[1-7].svg|https://coverartarchive.org/release/[a-f0-9-]{36}/front-500)$",
    )
    mbid: str = Field("", pattern="^([a-f0-9-]{36})?$")
    tracks: list[Track] = Field(min_length=1, max_length=200)
    purchased: str = ""
    price: str = ""
    condition: str = ""
    notes: str = Field("", max_length=2000)
    cleaned: list[str] = Field(default_factory=list, max_length=500)

    @model_validator(mode="after")
    def check_sides(self):
        sides = [t.side for t in self.tracks]
        if sides != sorted(sides, key=lambda s: (len(s), s)):
            raise ValueError("Group tracks by side in playing order")
        return self

    def split(self):
        fields = {"purchased", "price", "condition", "notes", "cleaned"}
        return self.model_dump(exclude=fields), self.model_dump(include=fields)


class Config(Model):
    mic: bool = False
    recognize: bool = False
    device: str = ""
    threshold: int = Field(-43, ge=-75, le=-10)
    loud_threshold: int | None = Field(None, ge=-60, le=-3)
    strict_threshold: int | None = Field(None, ge=-60, le=-3)
    interval: int = Field(160, ge=45, le=900)
    budget: int = Field(250, ge=0, le=100000)
    unit_cost: float = Field(0.005, ge=0, le=10)
    visual: bool = False
    public: bool = True
    mono: bool = False
    alerts: list[Literal["5", "1", "end", "runout"]] = ["5", "1", "end", "runout"]
    preferred: int | None = None
    scrobble: bool = False

    def speaker_gate(self):
        return (
            max(self.threshold, self.strict_threshold)
            if self.strict_threshold is not None
            else None
        )


class Recognition(Model):
    isrc: str = Field("", pattern=r"^(?:[A-Z]{2}[A-Z0-9]{3}[0-9]{7})?$")
    apple_id: str = Field("", pattern=r"^[0-9]{0,20}$")
    art: str = Field(
        "",
        max_length=512,
        pattern=r"^(|https://[a-z0-9-]+\.mzstatic\.com/image/[A-Za-z0-9_./%~-]{1,420})$",
    )
    title: Name
    artist: Name
    album: str = ""
    duration: Duration = 0
    position: float | None = Field(default=None, ge=0, le=14400)
    year: int = Field(0, ge=0, le=2200)
    genre: str = ""


class Device(Model):
    cpu: Percent = 0
    ram: Percent = 0
    disk: Percent = 0
    temp: float | None = None
    devices: list[str] = Field(default_factory=list, max_length=100)
    level: Unit = 0
    provider: Literal["audd", "shazamio"] = "audd"
    key: bool = False
    calls: int = Field(0, ge=0)
    mic: bool = False


class Event(Model):
    speaker_gate: int | None = Field(None, ge=-60, le=-3)
    wave: list[Annotated[int, Field(ge=0, le=31)]] = Field(default_factory=list, max_length=320)
    wave_end: int | None = Field(default=None, ge=0, le=9007199254740991)
    state: Literal[
        "idle", "recognizing", "unknown", "unavailable", "muted", "playing", "runout", "no_input"
    ]
    match: Recognition | None = None
    status: Device
    result: Literal["match", "miss", "error", "limit", "disabled", ""] = ""
    seq: int = Field(ge=0)
    boot: str = Field(pattern="^[a-f0-9]{32}$")


class Frame(Model):
    bands: list[Unit] = Field(min_length=24, max_length=24)
    level: Unit


class Correction(Model):
    title: Name
    artist: Name
    album: str = ""
    seconds: float = Field(ge=0, le=14400)
    side: str = Field("", pattern="^[A-Z]{0,2}$")
    record_id: int | None = None
    hidden: bool = False


class Stylus(Model):
    installed: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    lifetime: int = Field(ge=1, le=10000)
    offset: float = Field(ge=-10000, le=10000)
    name: Name


class Maintenance(Model):
    styli: list[Stylus] = Field(max_length=100)
    cleaning_days: int = Field(90, ge=1, le=5000)


class Login(Model):
    password: str = Field(min_length=1, max_length=256)


class CollectionVisibility(Model):
    hidden: bool
