import { Router, type IRouter, type Request, type Response } from "express";
import multer from "multer";
import { spawn } from "child_process";
import { unlink, writeFile } from "fs/promises";
import path from "path";
import { fileURLToPath } from "url";
import os from "os";
import { randomUUID } from "crypto";
import { logger } from "../lib/logger";

const router: IRouter = Router();

const upload = multer({
  dest: os.tmpdir(),
  limits: { fileSize: 50 * 1024 * 1024 },
  fileFilter(_req, file, cb) {
    if (file.mimetype === "application/pdf" || file.originalname.endsWith(".pdf")) {
      cb(null, true);
    } else {
      cb(new Error("Only PDF files are accepted"));
    }
  },
});

function runScript(script: string, args: string[]): Promise<string> {
  return new Promise((resolve, reject) => {
    const proc = spawn("python3", [script, ...args]);
    let stdout = "";
    let stderr = "";
    proc.stdout.on("data", (chunk: Buffer) => { stdout += chunk.toString(); });
    proc.stderr.on("data", (chunk: Buffer) => { stderr += chunk.toString(); });
    proc.on("close", (code) => {
      if (code !== 0) {
        reject(new Error(`Script exited with code ${code}: ${stderr}`));
        return;
      }
      resolve(stdout);
    });
    proc.on("error", (err) => {
      reject(new Error(`Failed to spawn script: ${err.message}`));
    });
  });
}

// Resolve scripts dir relative to this built file's directory so the path works
// in both dev (workspace/artifacts/api-server/dist/) and production (/home/artifacts/api-server/dist/).
const SCRIPTS_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../../scripts");

router.post(
  "/timetable/upload",
  upload.single("file"),
  async (req: Request, res: Response): Promise<void> => {
    if (!req.file) {
      res.status(400).json({ error: "No PDF file uploaded" });
      return;
    }

    const tmpPath = req.file.path;

    try {
      req.log.info({ filename: req.file.originalname }, "Extracting timetable from PDF");
      const stdout = await runScript(path.join(SCRIPTS_DIR, "extract_timetable.py"), [tmpPath]);
      const result = JSON.parse(stdout);
      res.json(result);
    } catch (err) {
      req.log.error({ err }, "Timetable extraction failed");
      res.status(500).json({ error: "Failed to extract timetable from PDF" });
    } finally {
      unlink(tmpPath).catch((err) => {
        logger.warn({ err, tmpPath }, "Failed to clean up temp PDF file");
      });
    }
  },
);

router.post("/timetable/export", async (req: Request, res: Response): Promise<void> => {
  const { entries, day } = req.body as { entries: unknown[]; day: string };

  if (!entries || !Array.isArray(entries) || !day) {
    res.status(400).json({ error: "entries array and day string are required" });
    return;
  }

  const entriesFile = path.join(os.tmpdir(), `entries-${randomUUID()}.json`);
  const outputFile = path.join(os.tmpdir(), `timetable-${randomUUID()}.xlsx`);

  try {
    await writeFile(entriesFile, JSON.stringify(entries));
    req.log.info({ day, count: entries.length }, "Exporting timetable to Excel");
    await runScript(path.join(SCRIPTS_DIR, "export_excel.py"), [entriesFile, day, outputFile]);
    const dayLabel = day.toLowerCase().replace(/\s/g, "-");
    res.setHeader("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet");
    res.setHeader("Content-Disposition", `attachment; filename="timetable-${dayLabel}.xlsx"`);
    res.sendFile(outputFile, (err) => {
      if (err) {
        req.log.error({ err }, "Failed to send Excel file");
      }
      Promise.all([unlink(entriesFile), unlink(outputFile)]).catch((e) => {
        logger.warn({ e }, "Failed to clean up temp export files");
      });
    });
  } catch (err) {
    req.log.error({ err }, "Excel export failed");
    unlink(entriesFile).catch(() => {});
    unlink(outputFile).catch(() => {});
    res.status(500).json({ error: "Failed to export timetable as Excel" });
  }
});

export default router;
