import json
import logging

from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)

RETAINED_COMMIT_IMAGES = 10


class ECRClient:
    def __init__(self, session):
        self.client = session.client('ecr')

    def get_image_uri(self, repository_url, tag):
        return f"{repository_url}:{tag}"

    def get_image_ref(self, repository_url, tag, digest=None) -> str:
        if digest:
            return f"{repository_url}@{digest}"
        return self.get_image_uri(repository_url, tag)

    def get_image_digest(self, repository_name, tag) -> str | None:
        try:
            response = self.client.describe_images(repositoryName=repository_name, imageIds=[{"imageTag": tag}])
            details = response.get("imageDetails") or []
            return details[0].get("imageDigest") if details else None
        except ClientError as e:
            logger.warning(f"Could not resolve image digest for {repository_name}:{tag}: {e}")
            return None

    def image_exists(self, repository_name, tag, digest=None) -> bool:
        image_id = {"imageDigest": digest} if digest else {"imageTag": tag}
        try:
            self.client.describe_images(repositoryName=repository_name, imageIds=[image_id])
            return True
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "ImageNotFoundException":
                return False
            raise

    @staticmethod
    def _lifecycle_policy():
        return {
            "rules": [
                {
                    "rulePriority": 1,
                    "description": "Never expire the moving -latest tag; task definitions reference it.",
                    "selection": {
                        "tagStatus": "tagged",
                        "tagPrefixList": ["latest"],
                        "countType": "imageCountMoreThan",
                        "countNumber": 9999,
                    },
                    "action": {"type": "expire"},
                },
                {
                    "rulePriority": 2,
                    "description": f"Retain the {RETAINED_COMMIT_IMAGES} most recent tagged images.",
                    "selection": {
                        "tagStatus": "tagged",
                        "tagPatternList": ["*"],
                        "countType": "imageCountMoreThan",
                        "countNumber": RETAINED_COMMIT_IMAGES,
                    },
                    "action": {"type": "expire"},
                },
                {
                    "rulePriority": 3,
                    "description": "Expire untagged layers left behind when a tag is overwritten.",
                    "selection": {
                        "tagStatus": "untagged",
                        "countType": "sinceImagePushed",
                        "countUnit": "days",
                        "countNumber": 7,
                    },
                    "action": {"type": "expire"},
                },
            ]
        }

    def ensure_lifecycle_policy(self, repository_name):
        try:
            self.client.put_lifecycle_policy(
                repositoryName=repository_name,
                lifecyclePolicyText=json.dumps(self._lifecycle_policy()),
            )
            logger.info(f"Applied ECR lifecycle policy to {repository_name}")
            return True
        except Exception as e:
            logger.warning(f"Could not apply ECR lifecycle policy to {repository_name}: {e}")
            return False

    @staticmethod
    def repository_name_from_url(repository_url):
        if not repository_url:
            return None
        return repository_url.split('/', 1)[-1] if '/' in repository_url else repository_url
