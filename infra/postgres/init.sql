-- Database per Service: одна інстанція PostgreSQL, окрема схема та окремий користувач на кожен сервіс.
-- Кожен користувач має права лише на власну схему — сервіси не можуть читати чужі дані напряму.
CREATE USER auth_user      WITH PASSWORD 'auth_pass';
CREATE USER packing_user   WITH PASSWORD 'packing_pass';
CREATE USER catalog_user   WITH PASSWORD 'catalog_pass';
CREATE USER analytics_user WITH PASSWORD 'analytics_pass';

CREATE SCHEMA auth      AUTHORIZATION auth_user;
CREATE SCHEMA packing   AUTHORIZATION packing_user;
CREATE SCHEMA catalog   AUTHORIZATION catalog_user;
CREATE SCHEMA analytics AUTHORIZATION analytics_user;

REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER ROLE auth_user      SET search_path = auth;
ALTER ROLE packing_user   SET search_path = packing;
ALTER ROLE catalog_user   SET search_path = catalog;
ALTER ROLE analytics_user SET search_path = analytics;
