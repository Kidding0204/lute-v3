BEGIN TRANSACTION;

PRAGMA foreign_keys=on;

CREATE TABLE textimages (
  "TiID" INTEGER PRIMARY KEY,
  "TiTxID" INTEGER NOT NULL,
  "TiFilename" TEXT NULL,
  "TiMediaType" VARCHAR(50) NULL,
  "TiParagraphIndex" INTEGER NOT NULL DEFAULT 0 CHECK ("TiParagraphIndex" >= 0),
  "TiSequence" INTEGER NOT NULL DEFAULT 0 CHECK ("TiSequence" >= 0),
  "TiAltText" TEXT NULL,
  "TiCaption" TEXT NULL,
  "TiUnavailableReason" VARCHAR(20) NULL,
  FOREIGN KEY("TiTxID") REFERENCES "texts" ("TxID") ON DELETE CASCADE
);

CREATE INDEX IdxTextImagesTxBoundary
ON textimages ("TiTxID", "TiParagraphIndex", "TiSequence", "TiID");

PRAGMA foreign_keys=off;

COMMIT;
