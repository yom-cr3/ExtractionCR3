import argparse
import copy
import shutil
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl"}
CHUNK_SIZE = 1024 * 1024


@dataclass
class Box:
    kind: bytes
    payload: bytes
    user_type: bytes = b""
    extended: bool = False
    children: list["Box"] | None = None

    def encode(self) -> bytes:
        body = (
            b"".join(child.encode() for child in self.children)
            if self.children is not None
            else self.payload
        )
        header_size = 8 + (8 if self.extended else 0) + len(self.user_type)
        size = header_size + len(body)
        if self.extended:
            header = struct.pack(">I4sQ", 1, self.kind, size)
        elif size < 2**32:
            header = struct.pack(">I4s", size, self.kind)
        else:
            header = struct.pack(">I4sQ", 1, self.kind, header_size + len(body))
        return header + self.user_type + body


@dataclass
class TopBox:
    offset: int
    size: int
    kind: bytes
    header_size: int


@dataclass
class Track:
    codec: str
    sizes: list[int]
    offsets: list[int]
    durations: list[int]
    timescale: int
    sample_sizes_box: Box
    offsets_box: Box
    time_table_box: Box
    media_header_box: Box
    track_header_box: Box


def parse_box(data: bytes, offset: int, end: int) -> tuple[Box, int]:
    if offset + 8 > end:
        raise ValueError("En-tête de boîte ISO BMFF tronqué")
    size32, kind = struct.unpack_from(">I4s", data, offset)
    header_size = 8
    extended = size32 == 1
    if extended:
        if offset + 16 > end:
            raise ValueError("Taille étendue tronquée")
        size = struct.unpack_from(">Q", data, offset + 8)[0]
        header_size = 16
    elif size32 == 0:
        size = end - offset
    else:
        size = size32

    user_type = b""
    if kind == b"uuid":
        if offset + header_size + 16 > end:
            raise ValueError("Identifiant UUID tronqué")
        user_type = data[offset + header_size : offset + header_size + 16]
        header_size += 16

    if size < header_size or offset + size > end:
        raise ValueError(f"Taille de boîte invalide pour {kind!r}")

    payload_start = offset + header_size
    payload_end = offset + size
    payload = data[payload_start:payload_end]
    children = None
    if kind in CONTAINERS:
        children = []
        child_offset = 0
        while child_offset < len(payload):
            child, next_offset = parse_box(payload, child_offset, len(payload))
            if next_offset <= child_offset:
                raise ValueError("Boîte enfant de taille nulle")
            children.append(child)
            child_offset = next_offset

    return Box(kind, payload, user_type, extended, children), offset + size


def read_top_boxes(file_obj, file_size: int) -> list[TopBox]:
    boxes = []
    offset = 0
    while offset < file_size:
        file_obj.seek(offset)
        header = file_obj.read(8)
        if len(header) != 8:
            raise ValueError("En-tête de boîte supérieure tronqué")
        size32, kind = struct.unpack(">I4s", header)
        header_size = 8
        if size32 == 1:
            extended_size = file_obj.read(8)
            if len(extended_size) != 8:
                raise ValueError("Taille étendue supérieure tronquée")
            size = struct.unpack(">Q", extended_size)[0]
            header_size = 16
        elif size32 == 0:
            size = file_size - offset
        else:
            size = size32
        if kind == b"uuid":
            header_size += 16
        if size < header_size or offset + size > file_size:
            raise ValueError(f"Taille supérieure invalide pour {kind!r}")
        boxes.append(TopBox(offset, size, kind, header_size))
        offset += size
    return boxes


def descendants(box: Box):
    if box.children is not None:
        for child in box.children:
            yield child
            yield from descendants(child)


def one_box(boxes: list[Box], kind: bytes) -> Box:
    matches = [box for box in boxes if box.kind == kind]
    if len(matches) != 1:
        raise ValueError(f"Une boîte {kind.decode('ascii')} unique était attendue")
    return matches[0]


def get_sizes(box: Box) -> list[int]:
    if len(box.payload) < 12:
        raise ValueError("Boîte stsz tronquée")
    fixed_size, count = struct.unpack_from(">II", box.payload, 4)
    if fixed_size:
        if len(box.payload) != 12:
            raise ValueError("Boîte stsz à taille fixe mal formée")
        return [fixed_size] * count
    expected = 12 + count * 4
    if len(box.payload) != expected:
        raise ValueError("Table stsz de longueur incohérente")
    return list(struct.unpack_from(">" + "I" * count, box.payload, 12))


def get_offsets(box: Box) -> list[int]:
    width = 8 if box.kind == b"co64" else 4
    if len(box.payload) < 8:
        raise ValueError("Table d’offsets tronquée")
    count = struct.unpack_from(">I", box.payload, 4)[0]
    if len(box.payload) != 8 + count * width:
        raise ValueError("Table d’offsets de longueur incohérente")
    fmt = "Q" if width == 8 else "I"
    return list(struct.unpack_from(">" + fmt * count, box.payload, 8))


def get_sample_durations(box: Box, sample_count: int) -> list[int]:
    if len(box.payload) < 8:
        raise ValueError("Boîte stts tronquée")
    entry_count = struct.unpack_from(">I", box.payload, 4)[0]
    if len(box.payload) != 8 + entry_count * 8:
        raise ValueError("Table stts de longueur incohérente")
    durations = []
    for index in range(entry_count):
        count, delta = struct.unpack_from(">II", box.payload, 8 + index * 8)
        durations.extend([delta] * count)
    if len(durations) != sample_count:
        raise ValueError("Nombre de durées stts différent du nombre d’échantillons")
    return durations


def get_timescale_and_duration(box: Box) -> tuple[int, int]:
    if not box.payload:
        raise ValueError("En-tête de durée tronqué")
    version = box.payload[0]
    if version == 0:
        timescale_offset, duration_offset, width = 12, 16, 4
    elif version == 1:
        timescale_offset, duration_offset, width = 20, 24, 8
    else:
        raise ValueError(f"Version d’en-tête non gérée: {version}")
    if len(box.payload) < duration_offset + width:
        raise ValueError("En-tête de durée tronqué")
    timescale = struct.unpack_from(">I", box.payload, timescale_offset)[0]
    duration_fmt = "I" if width == 4 else "Q"
    duration = struct.unpack_from(">" + duration_fmt, box.payload, duration_offset)[0]
    return timescale, duration


def set_duration(box: Box, duration: int, track_header: bool = False) -> None:
    version = box.payload[0]
    if track_header:
        if version == 0:
            offset, width = 20, 4
        elif version == 1:
            offset, width = 28, 8
        else:
            raise ValueError(f"Version tkhd non gérée: {version}")
    elif version == 0:
        offset, width = 16, 4
    elif version == 1:
        offset, width = 24, 8
    else:
        raise ValueError(f"Version d’en-tête non gérée: {version}")
    fmt = "I" if width == 4 else "Q"
    payload = bytearray(box.payload)
    struct.pack_into(">" + fmt, payload, offset, duration)
    box.payload = bytes(payload)


def parse_track(track_box: Box) -> Track:
    boxes = list(descendants(track_box))
    sample_description = one_box(boxes, b"stsd")
    if len(sample_description.payload) < 16:
        raise ValueError("Boîte stsd tronquée")
    entry_count = struct.unpack_from(">I", sample_description.payload, 4)[0]
    entry_size, codec_bytes = struct.unpack_from(">I4s", sample_description.payload, 8)
    if entry_count != 1 or entry_size > len(sample_description.payload) - 8:
        raise ValueError("Description de piste non prise en charge")
    codec = codec_bytes.decode("ascii")

    sample_sizes_box = one_box(boxes, b"stsz")
    sizes = get_sizes(sample_sizes_box)
    offset_tables = [box for box in boxes if box.kind in (b"co64", b"stco")]
    if len(offset_tables) != 1:
        raise ValueError("Une table co64 ou stco unique était attendue")
    offsets_box = offset_tables[0]
    offsets = get_offsets(offsets_box)
    if len(sizes) != len(offsets):
        raise ValueError("Nombre d’offsets différent du nombre d’échantillons")

    stsc = one_box(boxes, b"stsc")
    if len(stsc.payload) != 20 or struct.unpack_from(">I", stsc.payload, 4)[0] != 1:
        raise ValueError("Seule une entrée stsc est prise en charge")
    if struct.unpack_from(">III", stsc.payload, 8) != (1, 1, 1):
        raise ValueError("La piste doit avoir un échantillon par chunk")

    time_table_box = one_box(boxes, b"stts")
    durations = get_sample_durations(time_table_box, len(sizes))
    media_header_box = one_box(boxes, b"mdhd")
    timescale, _ = get_timescale_and_duration(media_header_box)
    track_header_box = one_box(boxes, b"tkhd")
    if not timescale:
        raise ValueError("Timescale mdhd invalide")

    return Track(
        codec,
        sizes,
        offsets,
        durations,
        timescale,
        sample_sizes_box,
        offsets_box,
        time_table_box,
        media_header_box,
        track_header_box,
    )


def set_sample_tables(track: Track, frame: int, new_offset: int) -> None:
    size = track.sizes[frame]
    sample_box = track.sample_sizes_box
    fixed_size = struct.unpack_from(">I", sample_box.payload, 4)[0]
    if fixed_size and fixed_size != size:
        raise ValueError("La taille fixe stsz ne correspond pas à l’échantillon")
    if fixed_size:
        sample_box.payload = sample_box.payload[:4] + struct.pack(">II", fixed_size, 1)
    else:
        sample_box.payload = (
            sample_box.payload[:4] + struct.pack(">II", 0, 1) + struct.pack(">I", size)
        )

    offsets_box = track.offsets_box
    if offsets_box.kind == b"co64":
        if new_offset >= 2**64:
            raise ValueError("Offset trop grand pour co64")
        offsets_box.payload = offsets_box.payload[:4] + struct.pack(">IQ", 1, new_offset)
    else:
        if new_offset >= 2**32:
            raise ValueError("Offset trop grand pour stco")
        offsets_box.payload = offsets_box.payload[:4] + struct.pack(">II", 1, new_offset)

    duration = track.durations[frame]
    track.time_table_box.payload = (
        track.time_table_box.payload[:4] + struct.pack(">III", 1, 1, duration)
    )
    set_duration(track.media_header_box, duration)
    set_duration(track.track_header_box, duration, track_header=True)


def copy_range(source, destination, offset: int, length: int) -> None:
    source.seek(offset)
    remaining = length
    while remaining:
        chunk = source.read(min(CHUNK_SIZE, remaining))
        if not chunk:
            raise IOError("Lecture tronquée du fichier source")
        destination.write(chunk)
        remaining -= len(chunk)


def build_frame(
    source,
    top_boxes: list[TopBox],
    moov: Box,
    mdat: TopBox,
    tracks: list[Track],
    frame: int,
    stage: Path,
    output_name: str,
    movie_timescale: int,
):
    frame_durations = {track.durations[frame] for track in tracks}
    track_timescales = {track.timescale for track in tracks}
    if len(frame_durations) != 1 or track_timescales != {movie_timescale}:
        raise ValueError("Les durées des pistes doivent partager le timescale du film")
    frame_duration = frame_durations.pop()

    selected = sorted(
        (track.offsets[frame], track.sizes[frame], index)
        for index, track in enumerate(tracks)
    )
    mdat_start = mdat.offset + mdat.header_size
    mdat_end = mdat.offset + mdat.size
    previous_end = mdat_start
    for offset, size, _ in selected:
        if size <= 0 or offset < mdat_start or offset + size > mdat_end:
            raise ValueError("Un échantillon sort des limites de mdat")
        if offset < previous_end:
            raise ValueError("Les plages d’échantillons de la trame se chevauchent")
        previous_end = offset + size

    new_moov = copy.deepcopy(moov)
    new_tracks = [parse_track(box) for box in new_moov.children if box.kind == b"trak"]
    if len(new_tracks) != len(tracks):
        raise ValueError("Structure moov incohérente")

    mdat_payload_size = sum(size for _, size, _ in selected)
    mdat_header_size = 8 if mdat_payload_size + 8 < 2**32 else 16
    cursor = 0
    new_offsets = [0] * len(tracks)
    for _, size, index in selected:
        new_offsets[index] = cursor
        cursor += size

    for index, track in enumerate(new_tracks):
        set_sample_tables(track, frame, 0)
    set_duration(one_box(new_moov.children, b"mvhd"), frame_duration)
    moov_bytes = new_moov.encode()

    position = 0
    new_mdat_payload_offset = None
    for box in top_boxes:
        if box.kind == b"moov":
            position += len(moov_bytes)
        elif box.kind == b"mdat":
            new_mdat_payload_offset = position + mdat_header_size
            position += mdat_header_size + mdat_payload_size
        else:
            position += box.size
    if new_mdat_payload_offset is None:
        raise ValueError("Boîte mdat absente")

    for index, track in enumerate(new_tracks):
        set_sample_tables(track, frame, new_mdat_payload_offset + new_offsets[index])
    moov_bytes = new_moov.encode()

    output_path = stage / output_name
    with output_path.open("xb") as destination:
        for box in top_boxes:
            if box.kind == b"moov":
                destination.write(moov_bytes)
            elif box.kind == b"mdat":
                mdat_size = mdat_header_size + mdat_payload_size
                if mdat_header_size == 8:
                    destination.write(struct.pack(">I4s", mdat_size, b"mdat"))
                else:
                    destination.write(struct.pack(">I4sQ", 1, b"mdat", mdat_size))
                for offset, size, _ in selected:
                    copy_range(source, destination, offset, size)
            else:
                copy_range(source, destination, box.offset, box.size)

    return output_path


def extract_burst(
    source_path: Path,
    output_dir: Path,
    *,
    progress_callback: Callable[[Path, int, int], None] | None = None,
    flat_output: bool = False,
) -> list[Path]:
    source_path = source_path.resolve(strict=True)
    output_dir = output_dir.resolve()
    if not source_path.is_file() or source_path.suffix.lower() != ".cr3":
        raise ValueError("Le fichier source doit être un CR3")
    if output_dir == source_path:
        raise ValueError("Le dossier de sortie ne peut pas être le fichier source")
    if flat_output:
        if not output_dir.is_dir():
            raise FileNotFoundError(f"Le dossier de sortie n’existe pas: {output_dir}")
    else:
        if output_dir.exists():
            raise FileExistsError(f"Le dossier de sortie existe déjà: {output_dir}")
        if not output_dir.parent.is_dir():
            raise FileNotFoundError(
                f"Le parent du dossier de sortie n’existe pas: {output_dir.parent}"
            )

    file_size = source_path.stat().st_size
    with source_path.open("rb") as source:
        top_boxes = read_top_boxes(source, file_size)
        moov_boxes = [box for box in top_boxes if box.kind == b"moov"]
        mdat_boxes = [box for box in top_boxes if box.kind == b"mdat"]
        if len(moov_boxes) != 1 or len(mdat_boxes) != 1:
            raise ValueError("Un seul moov et un seul mdat sont pris en charge")
        if not top_boxes or top_boxes[0].kind != b"ftyp":
            raise ValueError("Boîte ftyp absente")
        source.seek(top_boxes[0].offset + 8)
        if source.read(4) != b"crx ":
            raise ValueError("Le fichier ne semble pas être un conteneur Canon CR3")

        moov_top = moov_boxes[0]
        source.seek(moov_top.offset)
        moov_data = source.read(moov_top.size)
        moov, parsed_size = parse_box(moov_data, 0, len(moov_data))
        if parsed_size != len(moov_data) or moov.kind != b"moov":
            raise ValueError("Boîte moov invalide")
        movie_header = one_box(moov.children or [], b"mvhd")
        movie_timescale, _ = get_timescale_and_duration(movie_header)
        if not movie_timescale:
            raise ValueError("Timescale mvhd invalide")

        track_boxes = [box for box in moov.children or [] if box.kind == b"trak"]
        tracks = [parse_track(box) for box in track_boxes]
        codecs = [track.codec for track in tracks]
        if codecs != ["CRAW", "CRAW", "CRAW", "CTMD"]:
            raise ValueError(f"Pistes CR3 Burst non prises en charge: {codecs}")
        frame_counts = {len(track.sizes) for track in tracks}
        if len(frame_counts) != 1:
            raise ValueError("Les pistes n’ont pas le même nombre de trames")
        frame_count = frame_counts.pop()
        if frame_count < 2:
            raise ValueError("Le fichier ne contient pas plusieurs trames")

        output_names = [
            f"{source_path.stem}_{frame + 1}.CR3" for frame in range(frame_count)
        ]
        if flat_output:
            conflicts = [output_dir / name for name in output_names if (output_dir / name).exists()]
            if conflicts:
                paths = ", ".join(str(path) for path in conflicts)
                raise FileExistsError(f"Fichiers de sortie déjà présents: {paths}")

        mdat = mdat_boxes[0]
        stage_parent = output_dir if flat_output else output_dir.parent
        stage = Path(
            tempfile.mkdtemp(prefix=f".{source_path.stem}.tmp-", dir=stage_parent)
        )
        outputs = []
        try:
            try:
                import rawpy
            except ImportError as exc:
                raise RuntimeError("rawpy est requis pour valider les CR3 reconstruits") from exc

            for frame in range(frame_count):
                name = output_names[frame]
                output_path = build_frame(
                    source,
                    top_boxes,
                    moov,
                    mdat,
                    tracks,
                    frame,
                    stage,
                    name,
                    movie_timescale,
                )
                outputs.append(output_path)
                with rawpy.imread(str(output_path)) as raw:
                    rgb = raw.postprocess(output_bps=8)
                    if rgb.ndim != 3 or rgb.shape[2] != 3:
                        raise ValueError(
                            f"Le décodage RGB a échoué pour {output_path.name}"
                        )
                    del rgb
                if progress_callback is not None:
                    progress_callback(source_path, frame + 1, frame_count)

            if flat_output:
                committed = []
                try:
                    for staged_path in outputs:
                        destination = output_dir / staged_path.name
                        try:
                            output_file = destination.open("xb")
                        except FileExistsError as exc:
                            raise FileExistsError(
                                f"Le fichier de sortie existe déjà: {destination}"
                            ) from exc
                        committed.append(destination)
                        with output_file, staged_path.open("rb") as staged_file:
                            shutil.copyfileobj(staged_file, output_file, CHUNK_SIZE)
                except Exception:
                    for path in committed:
                        if path.exists():
                            path.unlink()
                    raise
                shutil.rmtree(stage)
                return committed

            stage.rename(output_dir)
            return [output_dir / path.name for path in outputs]
        except Exception:
            if stage.exists():
                shutil.rmtree(stage)
            raise


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Extrait les trames CR3 Burst en utilisant uniquement le fichier source."
    )
    parser.add_argument("source", type=Path, help="Fichier CR3 Burst")
    parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        help="Dossier de sortie neuf (défaut: <nom_source>_frames à côté du CR3)",
    )
    args = parser.parse_args()
    output_dir = args.output_dir or args.source.with_name(args.source.stem + "_frames")
    try:
        outputs = extract_burst(args.source, output_dir)
    except (OSError, ValueError, RuntimeError, struct.error) as exc:
        parser.exit(1, f"Erreur: {exc}\n")
    for path in outputs:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
