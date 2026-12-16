# Images build in the customer's subscription with ACR Tasks (quick runs, az acr build's API) on the
# infrastructure's own registry: no extra resource is needed. Launchpad's custom role already covers
# Microsoft.ContainerRegistry/registries/* on the resource group (scheduleRun, listBuildSourceUploadUrl,
# runs). Sources upload to the registry's own managed storage through a short-lived SAS URL.
