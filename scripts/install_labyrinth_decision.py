"""Install the pinned local decision server. Pass --archive to install offline."""
import argparse
from pathlib import Path
import shutil
import sys
import tempfile
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from pcr_maa.labyrinth.decision_component import RELEASE_URL, install_archive, install_directory, verify_payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', type=Path, default=ROOT, help='Maa-PCR player or checkout directory')
    parser.add_argument('--archive', type=Path, help='Official v1.0 labyrinth-windows-x64.zip')
    args = parser.parse_args()
    destination = install_directory(args.repository)
    if destination.exists():
        verify_payload(destination)
    elif args.archive:
        install_archive(args.repository, args.archive)
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
            archive = Path(tmp) / 'labyrinth-windows-x64.zip'
            with urllib.request.urlopen(RELEASE_URL, timeout=45) as source, archive.open('xb') as output:
                shutil.copyfileobj(source, output)
            install_archive(args.repository, archive)
    print(destination)


if __name__ == '__main__':
    main()
