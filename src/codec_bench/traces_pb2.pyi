from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class Curve(_message.Message):
    __slots__ = ("version", "points")
    VERSION_FIELD_NUMBER: _ClassVar[int]
    POINTS_FIELD_NUMBER: _ClassVar[int]
    version: int
    points: _containers.RepeatedCompositeFieldContainer[Point]
    def __init__(self, version: _Optional[int] = ..., points: _Optional[_Iterable[_Union[Point, _Mapping]]] = ...) -> None: ...

class Point(_message.Message):
    __slots__ = ("target_mbps", "series", "paced")
    TARGET_MBPS_FIELD_NUMBER: _ClassVar[int]
    SERIES_FIELD_NUMBER: _ClassVar[int]
    PACED_FIELD_NUMBER: _ClassVar[int]
    target_mbps: int
    series: _containers.RepeatedCompositeFieldContainer[Series]
    paced: Paced
    def __init__(self, target_mbps: _Optional[int] = ..., series: _Optional[_Iterable[_Union[Series, _Mapping]]] = ..., paced: _Optional[_Union[Paced, _Mapping]] = ...) -> None: ...

class Series(_message.Message):
    __slots__ = ("metric", "decimals", "deltas", "infinite", "worst_start", "worst_frames", "worst_mean")
    METRIC_FIELD_NUMBER: _ClassVar[int]
    DECIMALS_FIELD_NUMBER: _ClassVar[int]
    DELTAS_FIELD_NUMBER: _ClassVar[int]
    INFINITE_FIELD_NUMBER: _ClassVar[int]
    WORST_START_FIELD_NUMBER: _ClassVar[int]
    WORST_FRAMES_FIELD_NUMBER: _ClassVar[int]
    WORST_MEAN_FIELD_NUMBER: _ClassVar[int]
    metric: str
    decimals: int
    deltas: _containers.RepeatedScalarFieldContainer[int]
    infinite: _containers.RepeatedScalarFieldContainer[int]
    worst_start: int
    worst_frames: int
    worst_mean: float
    def __init__(self, metric: _Optional[str] = ..., decimals: _Optional[int] = ..., deltas: _Optional[_Iterable[int]] = ..., infinite: _Optional[_Iterable[int]] = ..., worst_start: _Optional[int] = ..., worst_frames: _Optional[int] = ..., worst_mean: _Optional[float] = ...) -> None: ...

class Paced(_message.Message):
    __slots__ = ("submitted_ns_deltas", "packet_ns_deltas", "packet_bytes", "child_cpu_seconds")
    SUBMITTED_NS_DELTAS_FIELD_NUMBER: _ClassVar[int]
    PACKET_NS_DELTAS_FIELD_NUMBER: _ClassVar[int]
    PACKET_BYTES_FIELD_NUMBER: _ClassVar[int]
    CHILD_CPU_SECONDS_FIELD_NUMBER: _ClassVar[int]
    submitted_ns_deltas: _containers.RepeatedScalarFieldContainer[int]
    packet_ns_deltas: _containers.RepeatedScalarFieldContainer[int]
    packet_bytes: _containers.RepeatedScalarFieldContainer[int]
    child_cpu_seconds: float
    def __init__(self, submitted_ns_deltas: _Optional[_Iterable[int]] = ..., packet_ns_deltas: _Optional[_Iterable[int]] = ..., packet_bytes: _Optional[_Iterable[int]] = ..., child_cpu_seconds: _Optional[float] = ...) -> None: ...
