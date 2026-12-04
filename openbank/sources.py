"""Independent Google Drive and local inbox readers."""
import os
from pathlib import Path
from tempfile import TemporaryFile

from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials
from requests import RequestException
from google.auth.exceptions import GoogleAuthError, RefreshError

from . import drive_login
from .store import failure, ingest_stream, settings

DRIVE_API = "https://www.googleapis.com/drive/v3/files"
SHEET_MIME = "application/vnd.google-apps.spreadsheet"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FOLDER_MIME = "application/vnd.google-apps.folder"
TABLE_EXTENSIONS = {".xlsx", ".csv", ".gz", ".json"}


def sync_inbox(folder=None, progress=None):
    return sync_folder(Path(folder or settings()["local_folder"]), "inbox", progress)


def sync_drive_desktop(folder, progress=None):
    if not folder:
        return [failure("drive", "Google Drive para escritorio", "Guarda la ruta de la carpeta que ves en Finder.")]
    return sync_folder(Path(folder), "drive", progress)


def sync_folder(folder, source, progress=None):
    results = []
    extensions = TABLE_EXTENSIONS | {".gsheet"} if source == "drive" else TABLE_EXTENSIONS
    try:
        files = sorted(file for file in folder.iterdir()
                       if not file.name.startswith(".") and file.suffix.lower() in extensions
                       and not file.is_symlink() and file.is_file())
    except OSError:
        return [failure(source, folder.name, "La carpeta no está disponible. Revisa su ruta y el acceso en Finder.")]
    if progress:
        progress(len(files))
    for file in files:
        try:
            if source == "drive" and file.suffix.lower() == ".gsheet":
                result = failure(source, file.name, "Descarga esta hoja de Google como Excel para importarla.")
            else:
                with file.open("rb") as stream:
                    result = ingest_stream(source, file.name, stream)
        except OSError:
            result = failure(source, file.name, "No fue posible leer el archivo.")
        results.append(result)
        if progress:
            progress(len(files), result)
    return results


def sync_drive(folder, progress=None):
    if not folder:
        return [failure("drive", "Google Drive", "Guarda primero el enlace o el ID de la carpeta.")]
    credentials_file = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    try:
        credentials = drive_login.credentials()
        if credentials is None and credentials_file:
            credentials = Credentials.from_service_account_file(credentials_file, scopes=[drive_login.SCOPE])
    except (OSError, ValueError, GoogleAuthError):
        return [failure("drive", "Google Drive", "No se pudieron leer las credenciales de la cuenta de servicio.")]
    if credentials is None:
        return [failure("drive", "Google Drive", "Inicia sesión con Google desde Centro de conexiones.")]
    results = []
    with AuthorizedSession(credentials) as session:
        params = {"q": f"'{folder}' in parents and trashed = false",
                  "fields": "nextPageToken,incompleteSearch,files(id,name,mimeType)",
                  "supportsAllDrives": "true", "includeItemsFromAllDrives": "true", "pageSize": 100}
        files = []
        try:
            metadata = session.get(f"{DRIVE_API}/{folder}", params={"fields": "mimeType,driveId,trashed",
                                   "supportsAllDrives": "true"}, timeout=20)
            metadata.raise_for_status()
            parent = metadata.json()
            if parent.get("mimeType") != FOLDER_MIME or parent.get("trashed"):
                return [failure("drive", "Google Drive", "El enlace debe corresponder a una carpeta disponible.")]
            if parent.get("driveId"):
                params.update(corpora="drive", driveId=parent["driveId"])
            while True:
                response = session.get(DRIVE_API, params=params, timeout=20)
                response.raise_for_status()
                page = response.json()
                if page.get("incompleteSearch"):
                    return [failure("drive", "Google Drive", "Drive devolvió una búsqueda incompleta.")]
                files.extend(page.get("files", []))
                token = page.get("nextPageToken")
                if not token:
                    break
                params["pageToken"] = token
        except RefreshError:
            return [failure("drive", "Google Drive", "Google no pudo renovar el acceso. Vuelve a iniciar sesión.")]
        except (RequestException, GoogleAuthError, ValueError):
            return [failure("drive", "Google Drive", "No se pudo listar la carpeta. Revisa su ID, acceso y configuración de Drive API.")]
        files = sorted((file for file in files if file["mimeType"] == SHEET_MIME or
                        Path(file["name"]).suffix.lower() in TABLE_EXTENSIONS),
                       key=lambda item: (item["name"], item["id"]))
        if progress:
            progress(len(files))
        for file in files:
            name, mime = file["name"], file["mimeType"]
            url = f'{DRIVE_API}/{file["id"]}'
            if mime == SHEET_MIME:
                name += ".xlsx"
                url += "/export"
                query = {"mimeType": XLSX_MIME}
            else:
                query = {"alt": "media", "supportsAllDrives": "true"}
            try:
                with TemporaryFile() as stream, session.get(url, params=query, stream=True, timeout=30) as response:
                    response.raise_for_status()
                    for chunk in response.iter_content(chunk_size=256 * 1024):
                        stream.write(chunk)
                    results.append(ingest_stream("drive", name, stream))
            except (OSError, RequestException, GoogleAuthError):
                results.append(failure("drive", name, "Drive no pudo descargar o exportar el archivo."))
            if progress:
                progress(len(files), results[-1])
    return results
