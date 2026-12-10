import jenkins
import requests

JENKINS_URL = "http://jenkins.example.com/"


def job_url(name: str) -> str:
    return JENKINS_URL + "".join(f"job/{part}/" for part in name.split("/"))


class FakeJenkinsTree:
    """A python-jenkins stand-in holding a tree of folders and jobs, for renames and relocations."""

    def __init__(self, items: set[str] | None = None, error: Exception | None = None):
        self.items = set(items or ())
        self.error = error
        self.calls: list[tuple] = []

    def _check(self) -> None:
        if self.error is not None:
            raise self.error

    def job_exists(self, name: str) -> bool | None:
        self._check()
        return True if name in self.items else None

    def get_job_info(self, name: str) -> dict:
        self._check()
        if name not in self.items:
            raise jenkins.NotFoundException(f"job[{name}] does not exist")
        return {"url": job_url(name), "fullName": name}

    def rename_job(self, from_name: str, to_name: str) -> None:
        self._check()
        self.calls.append(("rename", from_name, to_name))
        if from_name.rpartition("/")[0] != to_name.rpartition("/")[0]:
            raise jenkins.JenkinsException("rename failed, source and destination folder must be the same")
        self._move(from_name, to_name)

    def jenkins_open(self, req: requests.Request) -> str:
        self._check()
        source = next(name for name in self.items if req.url == f"{job_url(name)}move/move")
        destination = req.params["destination"].strip("/")
        self.calls.append(("relocate", source, req.params["destination"]))
        if destination and destination not in self.items:
            raise jenkins.JenkinsException(f"no folder {destination}")
        leaf = source.rpartition("/")[2]
        self._move(source, f"{destination}/{leaf}" if destination else leaf)
        return ""

    def delete_job(self, name: str) -> None:
        self._check()
        self.calls.append(("delete", name))
        if name not in self.items:
            raise jenkins.NotFoundException(f"job[{name}] does not exist")
        self.items.remove(name)

    def _move(self, old: str, new: str) -> None:
        if new in self.items:
            raise jenkins.JenkinsException(f"{new} already exists")
        self.items.remove(old)
        self.items.add(new)
