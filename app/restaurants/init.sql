-- One database per service (runs once, on first container start).
CREATE DATABASE IF NOT EXISTS restaurant_a_db;
CREATE DATABASE IF NOT EXISTS restaurant_b_db;
CREATE DATABASE IF NOT EXISTS aggregator_db;
