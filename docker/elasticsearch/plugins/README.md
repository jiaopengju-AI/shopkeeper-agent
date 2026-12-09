# Elasticsearch IK 插件

`elasticsearch-analysis-ik-8.19.10.zip` 约 4.5MB，不随仓库提交（见根目录 `.gitignore`）。

构建 Elasticsearch 镜像前：

1. 下载 `elasticsearch-analysis-ik-8.19.10.zip`；
2. 放到本目录，保持文件名不变；
3. 执行 `docker compose -f docker/docker-compose.yaml up -d --build`。

`../Dockerfile` 会 COPY 这个 zip 并安装。没有插件时，Dockerfile 的 COPY 会失败，属于预期行为。