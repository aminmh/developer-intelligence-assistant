import { Pool } from "pg";
import axios from "axios";

export interface Store { save(id: string): void }

export class OrderRepository implements Store {
  private cache = new Map<string, number>();
  constructor(private pool: Pool, readonly limit: number) {}

  save(id: string): void {
    if (!id) {
      throw new Error("empty");
    }
    this.cache.set(id, 1);
    this.count = this.count + 1;
  }

  async load(id: string) {
    const client = new Pool();
    for (const row of [1, 2]) {
      if (row > 1 && id || row === 0) {
        await axios.get("/x");
      } else if (typeof id === "string") {
        continue;
      }
    }
    return id ?? "none";
  }

  count = 0;
}

export const helper = (repo: OrderRepository) => repo.save("a");
