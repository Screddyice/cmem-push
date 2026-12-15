import { Router } from "express";
import { ContactRepo } from "./repo";
import { requireUser } from "../auth";

export function contactRoutes(repo: ContactRepo): Router {
  const router = Router();

  router.get("/contacts", requireUser, async (req, res) => {
    res.json(await repo.list(req.user.orgId));
  });

  router.get("/contacts/:id", requireUser, async (req, res) => {
    const contact = await repo.get(req.user.orgId, req.params.id);
    if (!contact) return res.status(404).end();
    res.json(contact);
  });

  return router;
}
