import { Router } from "express";
import type { Knex } from "knex";
import { requireUser, type AuthedRequest } from "../auth";

// Every query in this file goes through scoped(), which pins the caller's organisation.
function scoped(db: Knex, req: AuthedRequest, table: string) {
  return db(table).where(`${table}.org_id`, req.user.orgId);
}

export function taskRoutes(db: Knex): Router {
  const router = Router();

  router.get("/projects/:projectId/tasks", requireUser, async (req, res) => {
    const tasks = await scoped(db, req as AuthedRequest, "tasks")
      .where("tasks.project_id", req.params.projectId)
      .orderBy("tasks.created_at", "desc");
    res.json(tasks);
  });

  return router;
}
