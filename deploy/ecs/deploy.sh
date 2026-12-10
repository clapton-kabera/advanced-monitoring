#!/usr/bin/env bash
# Deploy observability-shop to ECS Fargate.
#
#   ./deploy/ecs/deploy.sh up        # build + push images, create/update stack, print URLs
#   ./deploy/ecs/deploy.sh build     # only build + push images to ECR
#   ./deploy/ecs/deploy.sh stack     # only create/update the CloudFormation stack (needs TAG=)
#   ./deploy/ecs/deploy.sh urls      # print the public URLs of the running tasks
#   ./deploy/ecs/deploy.sh destroy   # delete the stack (and, if asked, the ECR repos)
#
# Needs: aws CLI v2 (configured), docker with buildx. Region = $AWS_REGION or your CLI default.
# Practice alerts (1-minute windows) on ECS:  ALERT_RULES=alerts.practice.yml ./deploy/ecs/deploy.sh up
set -euo pipefail

STACK=${STACK:-observability-shop}
REGION=${AWS_REGION:-$(aws configure get region || true)}
[ -n "$REGION" ] || { echo "Set AWS_REGION or run 'aws configure'." >&2; exit 1; }
export AWS_REGION=$REGION AWS_DEFAULT_REGION=$REGION

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
HERE="$ROOT/deploy/ecs"
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
REGISTRY="$ACCOUNT.dkr.ecr.$REGION.amazonaws.com"
TAG_FROM_ENV=${TAG:-}
TAG=${TAG:-$(date +%Y%m%d-%H%M%S)}   # unique tag -> new task definition revision every deploy
ALERT_RULES=${ALERT_RULES:-alerts.yml}

# repo name | build context | Dockerfile (relative to context)
IMAGES=(
  "shop-gateway|services/gateway|Dockerfile"
  "shop-orders|services/orders|Dockerfile"
  "shop-inventory|services/inventory|Dockerfile"
  "shop-payments|services/payments|Dockerfile"
  "shop-db|db|Dockerfile"
  "shop-prometheus|prometheus|Dockerfile.ecs"
  "shop-grafana|grafana|Dockerfile.ecs"
)

build() {
  echo "==> Logging in to ECR $REGISTRY"
  aws ecr get-login-password | docker login --username AWS --password-stdin "$REGISTRY"
  for entry in "${IMAGES[@]}"; do
    IFS='|' read -r repo ctx dockerfile <<<"$entry"
    aws ecr describe-repositories --repository-names "$repo" >/dev/null 2>&1 \
      || aws ecr create-repository --repository-name "$repo" >/dev/null
    echo "==> $repo:$TAG"
    # --platform linux/amd64: Fargate tasks here are X86_64. Without it, an
    # Apple-silicon Mac builds arm64 images and the task fails with "exec format error".
    docker buildx build --platform linux/amd64 --provenance=false \
      --build-arg ALERT_RULES="$ALERT_RULES" \
      -f "$ROOT/$ctx/$dockerfile" -t "$REGISTRY/$repo:$TAG" --push "$ROOT/$ctx"
  done
  echo "$TAG" > "$HERE/.last-tag"
}

grafana_password() {
  # Generated once, kept locally (gitignored), reused on every deploy.
  local f="$HERE/.grafana-password"
  [ -s "$f" ] || (LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 16 > "$f")
  cat "$f"
}

stack() {
  local vpc subnets myip
  vpc=$(aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)
  [ "$vpc" != "None" ] || { echo "No default VPC in $REGION. Create one: aws ec2 create-default-vpc" >&2; exit 1; }
  subnets=$(aws ec2 describe-subnets --filters Name=vpc-id,Values="$vpc" Name=default-for-az,Values=true \
              --query 'Subnets[].SubnetId' --output text | tr '\t' ',')
  myip=$(curl -fsS https://checkip.amazonaws.com | tr -d '[:space:]')
  echo "==> Deploying stack $STACK (tag $TAG, VPC $vpc, access from $myip/32)"
  aws cloudformation deploy \
    --stack-name "$STACK" \
    --template-file "$HERE/cloudformation.yml" \
    --capabilities CAPABILITY_IAM \
    --no-fail-on-empty-changeset \
    --parameter-overrides \
      VpcId="$vpc" SubnetIds="$subnets" AllowedCidr="$myip/32" \
      ImageTag="$TAG" GrafanaAdminPassword="$(grafana_password)"
  echo "==> Waiting for ECS services to become stable (a few minutes on first deploy)"
  aws ecs wait services-stable --cluster "$STACK" --services obs shop
}

task_ip() {
  local task eni
  task=$(aws ecs list-tasks --cluster "$STACK" --service-name "$1" --desired-status RUNNING --query 'taskArns[0]' --output text)
  [ "$task" != "None" ] || { echo "-"; return; }
  eni=$(aws ecs describe-tasks --cluster "$STACK" --tasks "$task" \
        --query "tasks[0].attachments[0].details[?name=='networkInterfaceId'].value" --output text)
  aws ec2 describe-network-interfaces --network-interface-ids "$eni" \
    --query 'NetworkInterfaces[0].Association.PublicIp' --output text
}

urls() {
  local shop obs
  shop=$(task_ip shop); obs=$(task_ip obs)
  cat <<EOF

  Shop gateway   http://$shop:8000          (smoke test:  HOST=$shop ./scripts/smoke_test.sh)
  Chaos control  http://$shop:8003          (PAY=http://$shop:8003 ./scripts/chaos.sh errors)
  Grafana        http://$obs:3000           (admin / $(grafana_password))
  Prometheus     http://$obs:9090
  Jaeger         http://$obs:16686
  Logs           CloudWatch > Log groups > /ecs/observability-shop   (region $REGION)

  Load:  TARGET=http://$shop:8000 python3 loadgen/loadgen.py
  Note:  task IPs change whenever a task is replaced - rerun '$0 urls'.
EOF
}

destroy() {
  echo "==> Deleting stack $STACK"
  aws cloudformation delete-stack --stack-name "$STACK"
  aws cloudformation wait stack-delete-complete --stack-name "$STACK"
  read -r -p "Also delete the ECR repositories and their images? [y/N] " ans
  if [[ "$ans" =~ ^[Yy]$ ]]; then
    for entry in "${IMAGES[@]}"; do
      aws ecr delete-repository --repository-name "${entry%%|*}" --force >/dev/null 2>&1 && echo "deleted ${entry%%|*}" || true
    done
  fi
}

case "${1:-}" in
  up)      build; stack; urls ;;
  build)   build ;;
  stack)   TAG=${TAG_FROM_ENV:-$(cat "$HERE/.last-tag")}; stack; urls ;;
  urls)    urls ;;
  destroy) destroy ;;
  *) sed -n '2,12p' "$0"; exit 1 ;;
esac
