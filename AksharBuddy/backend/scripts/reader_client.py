"""Run the same requests against Flask in process or the verified local desktop server."""
from types import SimpleNamespace
import requests
from runtime_build import BUILD


class DesktopClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.trust_env = False

    def _request(self, method, path, **kwargs):
        response = self.session.request(method, 'http://127.0.0.1:5000' + path,
                                        timeout=(3, 180), allow_redirects=False, **kwargs)
        return SimpleNamespace(status_code=response.status_code, json=response.json())

    def get(self, path):
        return self._request('GET', path)

    def post(self, path, **kwargs):
        if "data" in kwargs:
            stream, name = kwargs["data"].pop("file")
            kwargs["files"] = {"file": (name, stream)}
        return self._request('POST', path, **kwargs)

    def delete(self, path):
        return self._request('DELETE', path)


def reader_client(live):
    if live:
        client = DesktopClient()
    else:
        from app import app
        client = app.test_client()
    health = client.get('/health').json
    if (health.get('service') != 'aksharbuddy' or health.get('backendBuild') != BUILD
            or health.get('ocr', {}).get('pipeline') != 'layout_v1'):
        raise RuntimeError('Start this checkout with the local layout_v1 pipeline before scoring.')
    return client
