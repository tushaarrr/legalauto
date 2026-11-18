// Load test for POST /conflicts/check — the deterministic, LLM-free screen.
// Nothing here calls /process or /ask, which would bill the LLM.
//
//   k6 run -e BASE=http://localhost:8001 -e TOKEN=... -e VUS=10 -e DURATION=20s qa/k6/conflict_check.js
import http from "k6/http";
import { check } from "k6";

const HISTORY = JSON.parse(open("../../backend/samples/matter_history.json"));

export const options = {
  vus: Number(__ENV.VUS || 10),
  duration: __ENV.DURATION || "20s",
  summaryTrendStats: ["avg", "med", "p(95)", "p(99)", "max"],
};

export default function () {
  // Half adverse (a former client named as the other side), half fresh names.
  const m = HISTORY[Math.floor(Math.random() * HISTORY.length)];
  const adverse = Math.random() < 0.5;
  const body = JSON.stringify({
    client_name: adverse ? "Load Test Client" : `Fresh Person ${__VU}-${__ITER}`,
    opposing_party: adverse ? m.client_name : "Unrelated Holdings LLC",
  });
  const res = http.post(`${__ENV.BASE}/conflicts/check`, body, {
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${__ENV.TOKEN}` },
  });
  check(res, {
    "status 200": (r) => r.status === 200,
    "adverse name flagged": (r) => !adverse || r.json("status") !== "CLEAR",
  });
}
