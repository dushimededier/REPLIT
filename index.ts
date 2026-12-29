import { Router, type IRouter } from "express";
import healthRouter from "./health";
import timetableRouter from "./timetable";

const router: IRouter = Router();

router.use(healthRouter);
router.use(timetableRouter);

export default router;
