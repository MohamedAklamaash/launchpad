# Deployment Edge Cases & Troubleshooting

This document covers common deployment issues and their solutions.

---

## Port Configuration Issues

### Low ports (1 to 1023), for example nginx images on port 80

Any container port from 1 to 65535 is accepted. Each target handles a low port itself:

- **ECS Fargate**: the nginx sidecar normally listens on 80 in the task's shared network namespace. For an app on port 80 the sidecar listens on 18080 instead and the service's load balancer, task definition and security group follow it (`aws/container_config.py` `sidecar_port`). A service updated to port 80 has its load balancer container port repointed in the same deployment.
- **Kubernetes (EKS, GKE, AKS, BYO)**: the app container keeps `drop: ALL` and `allowPrivilegeEscalation: false` and gains only `NET_BIND_SERVICE` when its port is below 1024. That capability is allowed under the baseline and restricted Pod Security profiles. It helps images whose process starts as root (the nginx master process does). An image that switches to a non-root user before binding a low port still needs to listen on a port of 1024 or more.
- **EC2 Docker host**: `docker run -p 80:<port>`; the container port can be anything, the host publishes 80.
- **Cloud Run and Container Apps**: the port is passed through as the ingress target port; both accept 1 to 65535.

The new-application wizard fills the Port field from the Dockerfile on every repository, branch or URL change and never carries a port from one repository to the next. A port you type for the repository you are on is kept.

### Issue: App listens on different port than configured

**Symptom**: 503 errors, NGINX logs show "waiting for port", task fails after 180s

**Cause**: Application hardcodes a port (e.g., 8080) but deployment is configured for different port (e.g., 8000)

**Solution**: Platform auto-detects app port. NGINX tries:
1. Configured port (from `application.port` field)
2. Common ports: 8080, 8000, 3000, 5000

**Fix**: Redeploy application. NGINX will detect the actual port.

**Best Practice**: Make your app read `PORT` environment variable:
```javascript
// Node.js
const PORT = process.env.PORT || 8080;
app.listen(PORT, '0.0.0.0');
```

```python
# Python
import os
port = int(os.getenv("PORT", 8000))
uvicorn.run(app, host="0.0.0.0", port=port)
```

---

### Issue: API endpoints return 404

**Symptom**: App loads but API calls fail with 404

**Cause**: App defines routes with base path prefix (e.g., `/app-name/api/users`)

**Solution**: Don't use `BASE_PATH` in route definitions. NGINX handles path stripping.

**Wrong** (FastAPI):
```python
app = FastAPI(root_path="/app-name")  # Don't do this
```

**Correct** (FastAPI):
```python
app = FastAPI()  # Define routes at root level
@app.get("/api/users")  # NGINX strips /app-name before forwarding
```

---

## Build Issues

### Issue: Docker Hub rate limit (429 errors)

**Symptom**: Build fails with "toomanyrequests: You have reached your pull rate limit"

**Cause**: Docker Hub limits anonymous pulls to 100 per 6 hours

**Solution**: Use ECR Public Gallery for base images

**Wrong**:
```dockerfile
FROM node:21-alpine
```

**Correct**:
```dockerfile
FROM public.ecr.aws/docker/library/node:21-alpine
```

---

### Issue: Build succeeds but image not found

**Symptom**: Task fails with "CannotPullContainerError"

**Cause**: Image tag mismatch between build and task definition

**Solution**: Platform uses `{app-name}-latest` tag consistently

**Verify**:
```bash
aws ecr describe-images \
  --repository-name infra-{id}-repo \
  --region us-west-2
```

---

## Target Group Issues

### Issue: Service created but targets never healthy

**Symptom**: ALB returns 503, target group shows "unhealthy"

**Cause**: App doesn't respond to health check on `/`

**Solution**: Ensure app responds to `GET /` with 200-499 status

**Example** (Express):
```javascript
app.get('/', (req, res) => {
  res.send('OK');
});
```

**Example** (FastAPI):
```python
@app.get("/")
def health():
    return {"status": "healthy"}
```

---

### Issue: Target group not attached to ALB

**Symptom**: Listener rule created but traffic doesn't route

**Cause**: AWS propagation delay

**Solution**: Platform waits 5s + verifies attachment before proceeding

---

## Resource Configuration Issues

### Issue: Task fails with "Invalid CPU or memory value"

**Symptom**: Task definition creation fails

**Cause**: Fargate requires specific CPU/memory combinations

**Solution**: Platform auto-rounds to valid combinations:
- 0.25 vCPU: 0.5-2 GB
- 0.5 vCPU: 1-4 GB
- 1 vCPU: 2-8 GB
- 2 vCPU: 4-16 GB
- 4 vCPU: 8-30 GB

---

## Networking Issues

### Issue: Container can't reach internet

**Symptom**: App fails to fetch external APIs, install packages

**Cause**: Tasks in private subnet without NAT Gateway

**Solution**: Platform provisions NAT Gateway in public subnet

**Verify**:
```bash
aws ec2 describe-nat-gateways \
  --filter "Name=vpc-id,Values=vpc-{id}" \
  --region us-west-2
```

---

### Issue: ALB can't reach containers

**Symptom**: Health checks fail, targets marked unhealthy

**Cause**: Security group doesn't allow traffic from ALB

**Solution**: Platform auto-adds ingress rule:
- Source: ALB security group
- Port: Application port (or 80 for NGINX)
- Protocol: TCP

---

## Deployment Workflow Issues

### Issue: Deployment stuck in BUILDING state

**Symptom**: Status never progresses past BUILDING

**Cause**: The image build failed or hit its timeout (30 minutes by default). Builds run
in your own AWS account, on the infrastructure's CodeBuild project (`infra-<id>-build`).

**Solution**: Open the deployment in the dashboard and read its build log, which streams
there live. The same log is in your CloudWatch, in the `/launchpad/build/infra-<id>`
log group. If the build never starts, the message names the cause: a CodeBuild
concurrent-build quota of 0 or 1 on a new account (raise *Concurrently running builds* in
Service Quotas), or an infrastructure onboarded before policy v11 that has no build
project yet (run *Refresh policy* from the infrastructure page).

---

### Issue: Deployment stuck in DEPLOYING state

**Symptom**: Task definition created but service never stable

**Cause**: Tasks failing health checks or crashing

**Solution**: Check ECS task logs:
```bash
aws logs tail /ecs/{app-name}-task \
  --region us-west-2 \
  --follow
```

---

## Common Error Messages

### "App never opened port after 180 seconds"

**Cause**: App not listening on any detected port

**Fix**: 
1. Check app logs for startup errors
2. Verify Dockerfile CMD starts the server
3. Ensure app listens on `0.0.0.0`, not `localhost`

---

### "Target group not attached to listener"

**Cause**: Listener rule creation failed

**Fix**: Check ALB listener rules:
```bash
aws elbv2 describe-rules \
  --listener-arn {listener-arn} \
  --region us-west-2
```

---

### "Service did not become stable within 300 seconds"

**Cause**: Tasks failing health checks repeatedly

**Fix**:
1. Check target group health: `aws elbv2 describe-target-health`
2. Verify app responds to `GET /` with 200-499
3. Check security group allows ALB → container traffic

---

## Debugging Checklist

When deployment fails:

1. **Check application logs**:
   ```bash
   aws logs tail /ecs/{app-name}-task --region us-west-2
   ```

2. **Check NGINX logs** (if using sidecar):
   ```bash
   aws logs tail /ecs/{app-name}-task --filter-pattern nginx --region us-west-2
   ```

3. **Check build logs**: open the deployment in the dashboard, or read the
   `/launchpad/build/infra-<id>` log group in your CloudWatch.

4. **Check ECS service events**:
   ```bash
   aws ecs describe-services \
     --cluster {cluster-name} \
     --services {service-name} \
     --region us-west-2
   ```

5. **Check target group health**:
   ```bash
   aws elbv2 describe-target-health \
     --target-group-arn {tg-arn} \
     --region us-west-2
   ```

---

## Prevention Best Practices

1. **Use ECR Public Gallery** for base images
2. **Listen on 0.0.0.0** not localhost
3. **Respond to GET /** for health checks
4. **Read PORT env var** instead of hardcoding
5. **Define routes at root level** (no base path in app code)
6. **Test locally** with Docker before deploying
7. **Check logs immediately** if deployment fails

---

## Getting Help

If you encounter an issue not covered here:

1. Check application logs in CloudWatch
2. Verify AWS resources are created correctly
