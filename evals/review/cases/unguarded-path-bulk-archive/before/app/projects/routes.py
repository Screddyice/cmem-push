from app.auth import current_user
from app.http import route, json_body
from app.projects import store


@route("GET", "/projects")
def list_projects(request):
    user = current_user(request)
    return store.list_for_org(request.db, user.org_id)


@route("POST", "/projects/<int:project_id>/archive")
def archive_project(request, project_id):
    user = current_user(request)
    store.archive(request.db, user.org_id, [project_id])
    return {"archived": [project_id]}


@route("POST", "/projects/archive")
def bulk_archive(request):
    user = current_user(request)
    ids = [int(i) for i in json_body(request)["ids"]]
    store.archive(request.db, user.org_id, ids)
    return {"archived": ids}
