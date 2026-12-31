"""Give every machine the same public signer list for local commit verification.

Adds declared signers and keeps host-only lines. Never touches signing keys.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
DECLARED = HERE / "provisioning/signing/allowed_signers"
SETTING = "gpg.ssh.allowedSignersFile"
KEY_TYPES = ("ssh-", "ecdsa-", "sk-")


def signer(line):
    """Return principals, options and key, or None for blanks, comments and unknown lines."""
    fields = line.split()
    if not fields or line.lstrip().startswith("#"):
        return None
    for index, field in enumerate(fields[1:-1], 1):
        if field.startswith(KEY_TYPES):
            return fields[0].strip('"').split(","), fields[1:index], fields[index + 1]
    return None


def declared():
    lines = [line for line in DECLARED.read_text().splitlines() if line.strip() and not line.startswith("#")]
    if not lines or not all(map(signer, lines)):
        raise ValueError(f"Invalid signer list in {DECLARED}")
    return lines


def missing(text):
    # A line with other options, such as an expiry or another namespace, is not
    # equivalent. ssh-keygen accepts a key when any of its lines matches.
    present = [entry for entry in map(signer, text.splitlines()) if entry]
    return [line for line in declared() if not any(
        key == signer(line)[2] and signer(line)[0][0] in principals and options in ([], ['namespaces="git"'])
        for principals, options, key in present)]


def host_only(text):
    known = {signer(line)[2] for line in declared()}
    return [entry for entry in map(signer, text.splitlines()) if entry and entry[2] not in known]


def configured():
    result = subprocess.run(["git", "config", "--global", "--includes", "--type=path", "--get", SETTING],
                            cwd=Path.home(), stdout=subprocess.PIPE, text=True, timeout=10)
    if result.returncode not in (0, 1):
        raise ValueError(f"Git cannot read {SETTING}")
    return Path(result.stdout.strip()) if result.returncode == 0 else None


def signers_file():
    file = Path.home() / ".ssh/allowed_signers"
    if file.is_symlink():
        raise ValueError(f"Manage {file} in its source checkout")
    return file


def install():
    file = signers_file()
    current = configured()
    if current not in (None, file):
        raise ValueError(f"{SETTING} points to {current}. Review it before using {file}.")
    original = text = file.read_text() if file.exists() else ""
    lines = missing(text)
    # git-signing appends this machine's key, which needs a complete last line.
    if lines or not text.endswith("\n"):
        file.parent.mkdir(mode=0o700, exist_ok=True)
        if text and not text.endswith("\n"):
            text += "\n"
        # Replace in one step. Git may be verifying a commit now.
        with tempfile.NamedTemporaryFile("w", dir=file.parent, prefix=".allowed_signers.", delete=False) as staged:
            staged.write(text + "".join(line + "\n" for line in lines))
        os.chmod(staged.name, 0o644)
        if (file.read_text() if file.exists() else "") != original:
            os.unlink(staged.name)
            raise ValueError(f"Concurrent change in {file}. Run make signers again.")
        os.replace(staged.name, file)
        print(f"Added {len(lines)} signers to {file}" if lines else f"Completed the last line of {file}")
    if current is None:
        # The Mac dotfiles own ~/.gitconfig and include the local file.
        local = os.getenv("BOOTSTRAP_GITCONFIG") or str(Path.home() / ".gitconfig.local")
        scope = ["--file", local] if sys.platform == "darwin" else ["--global"]
        subprocess.run(["git", "config", *scope, SETTING, str(file)], cwd=Path.home(), check=True, timeout=10)
        if configured() != file:
            raise ValueError(f"~/.gitconfig does not include {local}. Run make dotfiles first.")
        print(f"Set {SETTING} to {file}")


def audit():
    file = signers_file()
    text = file.read_text() if file.exists() else ""
    lines = missing(text)
    if lines:
        raise ValueError(f"{file} lacks {len(lines)} of {len(declared())} shared signers. Run make signers.")
    if configured() != file:
        raise ValueError(f"{SETTING} is not set to {file}. Run make signers.")
    for principals, _, key in host_only(text):
        print(f"Trusted only on this machine: {','.join(principals)} ...{key[-12:]}")
    print(f"{len(declared())} shared signers in {file}")


if __name__ == "__main__":
    try:
        {"install": install, "audit": audit}[sys.argv[1]]()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
