"""Bundle main.ino and its local headers for Wokwi's online editor."""

from pathlib import Path

FIRMWARE = Path(__file__).resolve().parent


def bundle() -> None:
    included = set()
    system_includes = {}
    code = []

    def add_file(path: Path) -> None:
        if path in included:
            return
        included.add(path)

        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith('#include "'):
                add_file(path.parent / line.split('"')[1])
            elif line.startswith("#include <"):
                system_includes[line] = None
            else:
                code.append(line)

    add_file(FIRMWARE / "main.ino")
    # Arduino inserts prototypes after the top includes. Keep their library types visible.
    output = FIRMWARE / "dist" / "wokwi_sketch.ino"
    output.parent.mkdir(exist_ok=True)
    output.write_text("\n".join([*system_includes, "", *code, ""]), encoding="utf-8")
    print(f"Bundled firmware into {output}")


if __name__ == "__main__":
    bundle()
