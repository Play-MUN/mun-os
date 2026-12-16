"""Recognize an exFAT package volume without mounting it or writing to it."""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass
class ExfatVolume:
    node: str  # the block device node that holds the volume
    dirty: bool  # its VolumeDirty flag: not closed by whatever wrote it last


def _exfat_boot_sector(node: Path) -> Optional[bytes]:
    try:
        with open(node, "rb") as handle:
            sector = handle.read(512)
    except OSError:
        return None
    # The exFAT boot sector: its name at byte 3, zeros where a FAT's
    # parameters would be, the boot signature at its end.
    if (
        len(sector) == 512
        and sector[3:11] == b"EXFAT   "
        and sector[11:64] == bytes(53)
        and sector[510:512] == b"\x55\xaa"
    ):
        return sector
    return None


def probe_exfat(device: Path, sys_block: Path) -> Optional[ExfatVolume]:
    """The exFAT volume of a removable medium, as people's cards are made:
    in the first partition of a partitioned medium, or on the whole medium.
    None when there is none: the medium is then judged as a card (ext4 on
    the whole medium) and refused if it is not one. Only the first partition
    is looked at; the kernel's own list of partitions says where it is."""
    name = device.name
    base = sys_block / name
    for candidate in (f"{name}1", f"{name}p1"):
        if (base / candidate).is_dir():
            device = device.with_name(candidate)
            break
    sector = _exfat_boot_sector(device)
    return ExfatVolume(str(device), bool(sector[106] & 0x02)) if sector else None
