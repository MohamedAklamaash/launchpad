"""URLconf for lane tests that serve the real HTTP API from the test process (the kind lane's
agent-mode half): the service's routes under /api/v1/, without the admin site that the test
settings do not install."""
from django.urls import include, path

urlpatterns = [path("api/v1/", include("api.routes"))]
