CREATE TABLE sources(file TEXT PRIMARY KEY, cursor INTEGER);
CREATE TABLE turns(file TEXT, pos INTEGER, stamp TEXT, topics TEXT,
        PRIMARY KEY(file,pos));
CREATE TABLE scope(file TEXT PRIMARY KEY, local INTEGER);
CREATE TABLE events(file TEXT,pos INTEGER,kind TEXT, PRIMARY KEY(file,pos));
CREATE TABLE sessions(id TEXT PRIMARY KEY,project TEXT,local INTEGER,cursor INTEGER);
CREATE TABLE messages(id INTEGER PRIMARY KEY, session TEXT,pos INTEGER,
            stamp TEXT, role TEXT, phase TEXT, topics TEXT, body BLOB, UNIQUE(session,pos));
CREATE TABLE reflections(
        id INTEGER PRIMARY KEY, parent INTEGER NOT NULL REFERENCES messages(id),
        written TEXT NOT NULL, body BLOB NOT NULL, token TEXT UNIQUE NOT NULL);
CREATE TABLE search_config(id INTEGER PRIMARY KEY,wrapped BLOB);
CREATE TABLE memory_briefs(
        parent INTEGER PRIMARY KEY REFERENCES messages(id), body BLOB NOT NULL);
CREATE TABLE image_readings(
        revision INTEGER PRIMARY KEY, parent INTEGER NOT NULL REFERENCES messages(id),
        created TEXT NOT NULL, body BLOB NOT NULL);
CREATE TABLE vocabulary(term BLOB PRIMARY KEY,label BLOB NOT NULL) WITHOUT ROWID;
CREATE TABLE postings(term BLOB,parent INTEGER,ref INTEGER,
        PRIMARY KEY(term,parent,ref)) WITHOUT ROWID;
CREATE TABLE search_pending(parent INTEGER,ref INTEGER,PRIMARY KEY(parent,ref));
CREATE TABLE qa_turns(
        id TEXT PRIMARY KEY, session TEXT, seq INTEGER, stamp TEXT, finished TEXT,
        source INTEGER, body BLOB, UNIQUE(session,seq));
CREATE TABLE qa_pending(
        session TEXT, source INTEGER, pos INTEGER, role TEXT, PRIMARY KEY(session,pos));
CREATE TABLE qa_cache(
        session TEXT PRIMARY KEY, signature BLOB, n INTEGER);
CREATE TABLE qa_snapshot(size INTEGER, modified INTEGER);
CREATE TABLE qa_encoded(id TEXT PRIMARY KEY, signature BLOB, line BLOB);
CREATE TABLE qa_decisions(revision INTEGER PRIMARY KEY,stamp TEXT NOT NULL,body BLOB NOT NULL);
CREATE TABLE qa_embedding(id TEXT PRIMARY KEY,version TEXT,body BLOB);
CREATE TABLE qa_cards(id TEXT PRIMARY KEY,version TEXT,body BLOB);
CREATE TABLE qa_words(word BLOB,id TEXT,PRIMARY KEY(word,id)) WITHOUT ROWID;
CREATE TABLE qa_topics(topic BLOB,id TEXT,PRIMARY KEY(topic,id)) WITHOUT ROWID;
CREATE TABLE auto_clues(
        id TEXT PRIMARY KEY,source INTEGER,stamp TEXT,version TEXT,body BLOB);
CREATE TABLE user_signals(
        source INTEGER PRIMARY KEY, correction INTEGER NOT NULL,body BLOB NOT NULL);
CREATE INDEX messages_time ON messages(stamp DESC);
CREATE INDEX reflection_parent ON reflections(parent,written);
CREATE INDEX image_versions ON image_readings(parent,revision);
CREATE INDEX postings_by_memory ON postings(parent,term,ref);
CREATE INDEX qa_inverse ON qa_words(id);
CREATE INDEX qa_topic_inverse ON qa_topics(id);
CREATE TRIGGER no_reflection_UPDATE BEFORE UPDATE ON reflections
                      BEGIN SELECT RAISE(ABORT,'append only'); END;
CREATE TRIGGER no_reflection_DELETE BEFORE DELETE ON reflections
                      BEGIN SELECT RAISE(ABORT,'append only'); END;
CREATE VIEW readable_messages AS
        SELECT id,session,pos,stamp,role,phase,topics,
            COALESCE((SELECT body FROM image_readings WHERE parent=m.id
                      ORDER BY revision DESC LIMIT 1),m.body) AS body
        FROM messages m;
CREATE TRIGGER queue_message AFTER INSERT ON messages WHEN new.phase!='commentary'
        BEGIN INSERT OR IGNORE INTO search_pending VALUES(new.id,0); END;
CREATE TRIGGER queue_note AFTER INSERT ON reflections
        BEGIN INSERT OR IGNORE INTO search_pending VALUES(new.parent,new.id); END;
PRAGMA user_version=0;
