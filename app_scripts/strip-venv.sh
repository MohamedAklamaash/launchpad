#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

echo "Starting structured environment cleanup..."
echo "Root directory: $ROOT_DIR"
echo ""

echo "Cleaning Identity Services..."

cd "$ROOT_DIR/identity-services" || exit 1

rm -rf node_modules
rm -rf packages/common/node_modules
rm -rf services/*/node_modules
rm -rf packages/common/dist
rm -rf services/*/dist

echo "Cleaning Gateway Service..."

cd "$ROOT_DIR/gateway-service" || exit 1

rm -rf venv
find . -name "__pycache__" -type d -exec rm -rf {} +
find . -name "*.pyc" -type f -delete

echo "Cleaning Deployment Services..."

cd "$ROOT_DIR/deployment-services" || exit 1

rm -rf venv
find . -name "__pycache__" -type d -exec rm -rf {} +
find . -name "*.pyc" -type f -delete

echo "Cleaning Payment Service..."

cd "$ROOT_DIR/payment-service" || exit 1

rm -rf venv
find . -name "__pycache__" -type d -exec rm -rf {} +
find . -name "*.pyc" -type f -delete

echo ""
echo "Structured cleanup complete."
