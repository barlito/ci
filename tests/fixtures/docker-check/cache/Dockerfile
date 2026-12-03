# Slow-to-build fixture (PHP extension compilation) used to observe the gha layer cache of docker-check
FROM dunglas/frankenphp:1.13-php8.5 AS base
RUN install-php-extensions intl zip opcache apcu pdo_pgsql pcntl

FROM base AS app
RUN php -m | grep -q intl

FROM base AS worker
RUN php -m | grep -q pcntl
