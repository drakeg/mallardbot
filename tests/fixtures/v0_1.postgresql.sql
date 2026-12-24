CREATE TABLE audit (
	id SERIAL NOT NULL,
	actor_id INTEGER,
	action VARCHAR(100) NOT NULL,
	details TEXT NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id)
);
CREATE TABLE providers (
	id SERIAL NOT NULL,
	name VARCHAR(80) NOT NULL,
	base_url VARCHAR(500) NOT NULL,
	encrypted_key TEXT NOT NULL,
	enabled BOOLEAN NOT NULL,
	PRIMARY KEY (id)
);
CREATE TABLE settings (
	key VARCHAR(80) NOT NULL,
	value TEXT NOT NULL,
	PRIMARY KEY (key)
);
CREATE TABLE users (
	id SERIAL NOT NULL,
	username VARCHAR(80) NOT NULL,
	password_hash TEXT NOT NULL,
	role VARCHAR(20) NOT NULL,
	enabled BOOLEAN NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id)
);
CREATE UNIQUE INDEX ix_users_username ON users (username);
CREATE TABLE agents (
	id SERIAL NOT NULL,
	name VARCHAR(80) NOT NULL,
	description TEXT NOT NULL,
	instructions TEXT NOT NULL,
	provider_id INTEGER NOT NULL,
	model VARCHAR(200) NOT NULL,
	temperature DOUBLE PRECISION NOT NULL,
	enabled BOOLEAN NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(provider_id) REFERENCES providers (id)
);
CREATE TABLE login_sessions (
	id SERIAL NOT NULL,
	user_id INTEGER NOT NULL,
	token_hash VARCHAR(64) NOT NULL,
	csrf_token VARCHAR(80) NOT NULL,
	expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	revoked BOOLEAN NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX ix_login_sessions_token_hash ON login_sessions (token_hash);
CREATE TABLE chats (
	id SERIAL NOT NULL,
	user_id INTEGER NOT NULL,
	agent_id INTEGER NOT NULL,
	title VARCHAR(160) NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(user_id) REFERENCES users (id),
	FOREIGN KEY(agent_id) REFERENCES agents (id)
);
CREATE TABLE messages (
	id SERIAL NOT NULL,
	chat_id INTEGER NOT NULL,
	role VARCHAR(16) NOT NULL,
	content TEXT NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(chat_id) REFERENCES chats (id) ON DELETE CASCADE
);
CREATE INDEX ix_messages_chat_id ON messages (chat_id);
