import { CctvView } from "../components/CctvView";

const PLANT_CCTV_BASE = import.meta.env.VITE_PLANT_CCTV_BASE ?? "/plant-cctv";

export function PlantCctv() {
  return (
    <section className="plant-cctv" aria-labelledby="plant-cctv-heading">
      <header className="page-head">
        <h1 id="plant-cctv-heading">공장 CCTV</h1>
      </header>
      <CctvView baseUrl={PLANT_CCTV_BASE} />
    </section>
  );
}
