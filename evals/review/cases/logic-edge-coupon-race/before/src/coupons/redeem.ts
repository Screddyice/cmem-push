import type { Db } from "../db";
import { HttpError } from "../errors";

export async function redeemCoupon(db: Db, orgId: string, code: string, orderId: string) {
  const coupon = await db.one(
    "SELECT id, percent_off FROM coupons WHERE org_id = $1 AND code = $2 AND active",
    [orgId, code],
  );
  if (!coupon) throw new HttpError(404, "coupon not found");

  await db.none(
    "INSERT INTO coupon_redemptions (coupon_id, order_id) VALUES ($1, $2)",
    [coupon.id, orderId],
  );
  return { percentOff: coupon.percent_off };
}
