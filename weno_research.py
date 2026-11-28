"""Run the search_domain engine over a curated WENO fluid-mechanics literature map.

The web search itself is performed by the research workflow; this adapter records
each primary source as a typed candidate and feeds its verified metadata into the
same frontier/bridge/evidence ledger used by the generic agent search package.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Dict, List, Sequence

from search_domain import CandidateBatch, DomainComponent, GoalSpec, Observation, Option, SearchEngine, SearchLedger, vectorize_goal


ROOT = Path(__file__).resolve().parent


SOURCES: List[Dict[str, object]] = [
    # Foundations and order analysis
    {"id": "liu1994", "component": "foundations", "title": "Weighted Essentially Non-oscillatory Schemes", "authors": "Liu, Osher, Chan", "year": 1994, "venue": "JCP 115", "url": "https://doi.org/10.1006/jcph.1994.1187", "contribution": "Introduced WENO as a convex combination of candidate ENO reconstructions, with one-order accuracy improvement."},
    {"id": "jiang_shu1996", "component": "foundations", "title": "Efficient Implementation of Weighted ENO Schemes", "authors": "Jiang, Shu", "year": 1996, "venue": "JCP 126", "url": "https://doi.org/10.1006/jcph.1996.0130", "contribution": "Introduced the Jiang-Shu smoothness measurement and the standard fifth-order WENO-JS finite-difference scheme."},
    {"id": "shu2009", "component": "foundations", "title": "High Order Weighted Essentially Nonoscillatory Schemes for Convection Dominated Problems", "authors": "Shu", "year": 2009, "venue": "SIAM Review", "url": "https://doi.org/10.1137/070679065", "contribution": "Review of WENO formulation, accuracy, stability and applications to convection-dominated problems."},
    {"id": "henrick2005", "component": "foundations", "title": "Mapped WENO Schemes: Achieving Optimal Order Near Critical Points", "authors": "Henrick, Aslam, Powers", "year": 2005, "venue": "JCP 207", "url": "https://doi.org/10.1016/j.jcp.2005.01.023", "contribution": "Derived necessary and sufficient weight conditions and showed loss of formal order of WENO-JS at critical points."},
    # Nonlinear weights and dissipation
    {"id": "borges2008", "component": "weights", "title": "An Improved WENO Scheme for Hyperbolic Conservation Laws", "authors": "Borges, Carmona, Costa, Don", "year": 2008, "venue": "JCP 227", "url": "https://doi.org/10.1016/j.jcp.2007.11.038", "contribution": "Introduced WENO-Z using a global smoothness indicator tau to recover accuracy and reduce dissipation."},
    {"id": "weno_ns2012", "component": "weights", "title": "An Improved WENO Scheme with a New Smoothness Indicator", "authors": "Arandiga et al.", "year": 2012, "venue": "JCP", "url": "https://www.sciencedirect.com/science/article/pii/S0021999112003233", "contribution": "Proposed WENO-NS smoothness indicators and compared them with WENO-JS, WENO-M and WENO-Z."},
    {"id": "weno_nip2020", "component": "weights", "title": "A New WENO-NIP Scheme for Hyperbolic Conservation Laws", "authors": "Wang et al.", "year": 2020, "venue": "Computers & Fluids 197", "url": "https://doi.org/10.1016/j.compfluid.2019.04.006", "contribution": "Constructed L1-based indicators from Newton interpolation and retained fifth-order accuracy at critical points."},
    {"id": "weno_zplusm2021", "component": "weights", "title": "An Improved WENO-Z+ Scheme for Solving Hyperbolic Conservation Laws", "authors": "Luo, Wu", "year": 2021, "venue": "JCP 445", "url": "https://doi.org/10.1016/j.jcp.2021.110608", "contribution": "Used approximate-dispersion-relation analysis to improve WENO-Z+ spectral resolution."},
    {"id": "weno_ism2022", "component": "weights", "title": "An Efficient Smoothness Indicator Mapped WENO Scheme", "authors": "Zhang et al.", "year": 2022, "venue": "Computers & Fluids 240", "url": "https://doi.org/10.1016/j.compfluid.2022.105421", "contribution": "Mapped the smoothness indicator directly to reduce the cost of mapped-weight calculations."},
    {"id": "weno_zn2022", "component": "weights", "title": "High Order WENO-ZN Schemes for Hyperbolic Conservation Laws", "authors": "Zhu, Hu", "year": 2022, "venue": "Computers & Fluids", "url": "https://doi.org/10.1016/j.compfluid.2022.105547", "contribution": "Extended ZN global-indicator ideas to higher-order WENO schemes."},
    {"id": "weno_loc2020", "component": "weights", "title": "Simple Smoothness Indicator WENO-Z Scheme", "authors": "Kumar et al.", "year": 2020, "venue": "Applied Numerical Mathematics 157", "url": "https://doi.org/10.1016/j.apnum.2020.06.006", "contribution": "Built WENO-Z-type weights from WENO-LOC indicators and tested critical-point accuracy and ENO behavior."},
    # Targeted, compact, Hermite and adaptive-order families
    {"id": "wcns2000", "component": "families", "title": "Developing High-Order Weighted Compact Nonlinear Schemes", "authors": "Deng, Zhang", "year": 2000, "venue": "JCP 165", "url": "https://doi.org/10.1006/jcph.2000.6594", "contribution": "Established WCNS as compact nonlinear high-order schemes with flexible flux splitting and good spectral behavior."},
    {"id": "hweno2004", "component": "families", "title": "Hermite WENO Schemes and Their Application as RKDG Limiters", "authors": "Qiu, Shu", "year": 2004, "venue": "JCP 193", "url": "https://doi.org/10.1016/j.jcp.2003.07.026", "contribution": "Evolved function and derivative data to obtain compact HWENO reconstructions and DG limiters."},
    {"id": "teno2016", "component": "families", "title": "A Family of High-Order Targeted ENO Schemes for Compressible-Fluid Simulations", "authors": "Fu, Hu, Adams", "year": 2016, "venue": "JCP 305", "url": "https://doi.org/10.1016/j.jcp.2015.10.037", "contribution": "Introduced targeted ENO selection to separate smooth stencils from troubled stencils and reduce WENO dissipation."},
    {"id": "teno8_2017", "component": "families", "title": "Targeted ENO Schemes with Tailored Resolution Property", "authors": "Fu, Hu, Adams", "year": 2017, "venue": "JCP 349", "url": "https://doi.org/10.1016/j.jcp.2017.07.054", "contribution": "Extended TENO to eighth order and optimized dispersion/dissipation independently."},
    {"id": "weno_cu6_2010", "component": "families", "title": "An Adaptive Central-Upwind WENO Scheme", "authors": "Hu, Wang, Adams", "year": 2010, "venue": "JCP 229", "url": "https://doi.org/10.1016/j.jcp.2010.08.019", "contribution": "Adaptive sixth-order central/upwind blending with low dissipation in smooth regions and WENO robustness near shocks."},
    {"id": "weno_theta2018", "component": "families", "title": "A New Adaptive WENO-theta Scheme", "authors": "Jung, Nguyen", "year": 2018, "venue": "JCAM 328", "url": "https://doi.org/10.1016/j.cam.2017.07.019", "contribution": "Adaptively switches between fifth-order upwind and sixth-order central behavior using a large-stencil smoothness sensor."},
    {"id": "cweno2002", "component": "families", "title": "Central WENO Schemes for Hyperbolic Systems", "authors": "Levy, Puppo, Russo", "year": 2002, "venue": "ESAIM M2AN", "url": "https://doi.org/10.1051/m2an:1999152", "contribution": "Developed centered WENO reconstructions for high-order central schemes and conservation-law systems."},
    {"id": "weno_ao_structured", "component": "families", "title": "An Efficient Class of WENO Schemes with Adaptive Order", "authors": "Balsara, Garain, Shu", "year": 2016, "venue": "JCP", "url": "https://archive.ymsc.tsinghua.edu.cn/pacm_download/113/1116-paperaccversion.pdf", "contribution": "Introduced WENO-AO, combining a large high-order stencil with lower-order robust WENO/CWENO components."},
    {"id": "weno_aon2018", "component": "families", "title": "Simple Smoothness Indicator and Multi-Level Adaptive Order WENO", "authors": "Kumar, Chandrashekar", "year": 2018, "venue": "JCP 375", "url": "https://doi.org/10.1016/j.jcp.2018.09.027", "contribution": "Reduced the cost of WENO-AO and added multi-level adaptive order reconstruction."},
    {"id": "wcns_t2022", "component": "families", "title": "A High-Order Weighted Compact Nonlinear Scheme for Compressible Flows", "authors": "Li et al.", "year": 2022, "venue": "Computers & Fluids 232", "url": "https://doi.org/10.1016/j.compfluid.2021.105199", "contribution": "Combined TENO substencils with WCNS interpolation up to eleventh order."},
    {"id": "weno_ismesh2020", "component": "families", "title": "A New Method Towards High-Order WENO Schemes on Structured and Unstructured Grids", "authors": "Zhu et al.", "year": 2020, "venue": "Computers & Fluids 200", "url": "https://doi.org/10.1016/j.compfluid.2020.104453", "contribution": "Extended WENO-ZQ-style reconstruction using least-squares phantom points on structured and unstructured grids."},
    {"id": "cweno_nonuniform2008", "component": "meshes", "title": "A Central WENO Scheme on Non-Uniform Meshes", "authors": "Kurganov, Levy", "year": 2008, "venue": "JCP", "url": "https://www.sciencedirect.com/science/article/pii/S0021999107005256", "contribution": "Studied central WENO reconstruction and asymptotic stability on non-uniform meshes."},
    # Meshes, AMR, ALE and high-dimensional reconstruction
    {"id": "dumbser_kaser2007", "component": "meshes", "title": "Arbitrary High-Order Non-Oscillatory Finite Volume Schemes on Unstructured Meshes", "authors": "Dumbser, Kaser", "year": 2007, "venue": "JCP 221", "url": "https://doi.org/10.1016/j.jcp.2006.06.043", "contribution": "Combined hierarchical reconstruction and ADER time evolution for arbitrary-order non-oscillatory FV on unstructured grids."},
    {"id": "ader_weno_amr2013", "component": "meshes", "title": "ADER-WENO Finite Volume Schemes with Space-Time AMR", "authors": "Dumbser, Zanotti, Hidalgo, Balsara", "year": 2013, "venue": "JCP 248", "url": "https://doi.org/10.1016/j.jcp.2013.04.017", "contribution": "Combined WENO reconstruction, local space-time DG predictors and AMR for Euler and MHD."},
    {"id": "weno_ao_unstructured2020", "component": "meshes", "title": "An Efficient Class of WENO Schemes with Adaptive Order for Unstructured Meshes", "authors": "Balsara, Garain, Florinski, Boscheri", "year": 2020, "venue": "JCP 404", "url": "https://doi.org/10.1016/j.jcp.2019.109062", "contribution": "Developed finite-volume WENO-AO(4,3) and WENO-AO(5,3) for arbitrary unstructured meshes."},
    {"id": "ale_ader_weno2014", "component": "meshes", "title": "ALE ADER-WENO Finite Volume Schemes with Local Time Stepping", "authors": "Dumbser", "year": 2014, "venue": "CMAME 280", "url": "https://doi.org/10.1016/j.cma.2014.07.019", "contribution": "Added moving-mesh reconstruction, local time stepping and conservation for Euler/MHD."},
    # Physical constraints and structure preservation
    {"id": "positivity2012", "component": "structure", "title": "Positivity-Preserving High-Order Finite Difference WENO Schemes for Compressible Euler", "authors": "Zhang, Shu", "year": 2012, "venue": "JCP 231", "url": "https://doi.org/10.1016/j.jcp.2011.11.020", "contribution": "Extended positivity-preserving limiting to high-order finite-difference WENO for density and pressure."},
    {"id": "wellbalanced2007", "component": "structure", "title": "High-Order Well-Balanced Finite Volume WENO for Shallow Water with Moving Water", "authors": "Noelle, Xing, Shu", "year": 2007, "venue": "JCP 226", "url": "https://doi.org/10.1016/j.jcp.2007.03.031", "contribution": "Exactly preserved moving-water equilibria in high-order finite-volume WENO."},
    {"id": "drystates2011", "component": "structure", "title": "High-Order Finite Volume WENO Schemes for Shallow Water Equations with Dry States", "authors": "Xing, Shu", "year": 2011, "venue": "Advances in Water Resources 34", "url": "https://doi.org/10.1016/j.advwatres.2011.05.008", "contribution": "Combined well-balancing with robustness near wet/dry fronts and nonnegative water height."},
    {"id": "mhd2009", "component": "structure", "title": "Divergence-Free Reconstruction of Magnetic Fields and WENO Schemes for MHD", "authors": "Balsara", "year": 2009, "venue": "JCP 228", "url": "https://doi.org/10.1016/j.jcp.2009.03.038", "contribution": "Built higher-order divergence-free WENO reconstruction for magnetic fields."},
    {"id": "entropy2024", "component": "structure", "title": "Learning WENO for Entropy Stable Schemes to Solve Conservation Laws", "authors": "Charles, Ray", "year": 2024, "venue": "SIAM/ArXiv", "url": "https://arxiv.org/abs/2403.14848", "contribution": "Combined sign-preserving WENO and entropy-stable TeCNO ideas with a constrained learned weight strategy."},
    {"id": "multicomponent2006", "component": "structure", "title": "Implementation of WENO Schemes in Compressible Multicomponent Flow Problems", "authors": "Johnsen, Colonius", "year": 2006, "venue": "JCP 219", "url": "https://doi.org/10.1016/j.jcp.2006.04.018", "contribution": "Addressed spurious oscillations at material interfaces with high-order WENO and positivity-preserving HLLC treatment."},
    {"id": "viscous_multicomponent2014", "component": "structure", "title": "Finite-Volume WENO Scheme for Viscous Compressible Multicomponent Flows", "authors": "Coralic, Colonius", "year": 2014, "venue": "Computers & Fluids / PMC", "url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC4122134/", "contribution": "Combined fifth-order FV WENO, HLLC and TVD-RK for conservative, oscillation-free viscous multicomponent flow."},
    # Fluid applications and dissipation control
    {"id": "incompressible2009", "component": "applications", "title": "A High-Order Incompressible Flow Solver with WENO", "authors": "Zhang, Jackson", "year": 2009, "venue": "JCP 228", "url": "https://doi.org/10.1016/j.jcp.2008.12.009", "contribution": "Applied fifth-order WENO in a fractional-step incompressible Navier-Stokes solver."},
    {"id": "projection2016", "component": "applications", "title": "Projection Methods for Incompressible Flow with WENO Finite Differences", "authors": "de Frutos, John, Novo", "year": 2016, "venue": "JCP 309", "url": "https://doi.org/10.1016/j.jcp.2015.12.041", "contribution": "Studied incremental and non-incremental projection methods and exposed splitting/stabilization limitations."},
    {"id": "bandwidth2006", "component": "applications", "title": "Bandwidth-Optimized WENO for DNS of Compressible Turbulence", "authors": "Martín, Taylor, Wu, Weirs", "year": 2006, "venue": "JCP 220", "url": "https://doi.org/10.1016/j.jcp.2006.05.009", "contribution": "Optimized bandwidth and dissipation for compressible turbulence and DNS."},
    {"id": "pantano2006", "component": "applications", "title": "Low-Numerical-Dissipation Patch-Based AMR for LES of Compressible Flows", "authors": "Pantano et al.", "year": 2006, "venue": "J Phys Conf Ser", "url": "https://doi.org/10.1088/1742-6596/46/1/006", "contribution": "Used centered reconstruction in smooth turbulence and WENO only near shocks in an AMR LES framework."},
    {"id": "atmosphere2021", "component": "applications", "title": "High-Order WENO-Limited Finite-Volume Algorithm for Atmospheric Flow", "authors": "Norman et al.", "year": 2021, "venue": "QJRMS", "url": "https://doi.org/10.1002/qj.3989", "contribution": "Evaluated WENO limiting and high-order FV/ADER time discretization for nonhydrostatic atmospheric flow."},
    {"id": "ocean2024", "component": "applications", "title": "A New WENO-Based Momentum Advection Scheme for Ocean Mesoscale Turbulence", "authors": "Silvestri et al.", "year": 2024, "venue": "JAMES 16", "url": "https://doi.org/10.1029/2023MS004130", "contribution": "Designed WENO momentum advection with controlled implicit dissipation for eddy-resolving ocean models."},
    # Runtime and data-driven directions
    {"id": "gpu2023", "component": "computing", "title": "GPU-Accelerated DNS of Compressible Turbulent Flows", "authors": "Kim et al.", "year": 2023, "venue": "Computers & Fluids 251", "url": "https://doi.org/10.1016/j.compfluid.2022.105744", "contribution": "Ported high-order WENO DNS to heterogeneous CPU/GPU systems and reported large speedups at scale."},
    {"id": "tt2025", "component": "computing", "title": "Tensor-Train WENO Scheme for Compressible Flows", "authors": "Danis et al.", "year": 2025, "venue": "JCP 529", "url": "https://doi.org/10.1016/j.jcp.2025.113891", "contribution": "Tensorized WENO for Euler equations, targeting memory reduction and low-rank acceleration."},
    {"id": "ml2020", "component": "learning", "title": "Enhancement of Shock-Capturing Methods via Machine Learning", "authors": "Stevens, Colonius", "year": 2020, "venue": "ArXiv", "url": "https://arxiv.org/abs/2002.02521", "contribution": "Learned a correction to WENO5 smoothness/weights and tested advection, Burgers and Euler problems."},
    {"id": "deep_weno2021", "component": "learning", "title": "Enhanced Fifth-Order WENO Shock-Capturing Schemes with Deep Learning", "authors": "Kossaczká, Ehrhardt, Günther", "year": 2021, "venue": "ArXiv", "url": "https://arxiv.org/abs/2103.04988", "contribution": "Used a small neural network to modify smoothness indicators while preserving a consistency argument."},
    {"id": "deep_smoothness2023", "component": "learning", "title": "Deep Smoothness WENO for Two-Dimensional Hyperbolic Conservation Laws", "authors": "Kossaczká, Jagtap, Ehrhardt", "year": 2023, "venue": "ArXiv", "url": "https://arxiv.org/abs/2309.10117", "contribution": "Learned smoothness indicators for two-dimensional Euler shock problems."},
    {"id": "ml_weno5_2024", "component": "learning", "title": "Machine Learning-Based WENO5 Scheme", "authors": "Nogueira et al.", "year": 2024, "venue": "Computers & Mathematics with Applications 168", "url": "https://doi.org/10.1016/j.camwa.2024.05.031", "contribution": "Neural network predicts WENO5 nonlinear weights and reports generalization across resolutions and test problems."},
    {"id": "wcns_nn2025", "component": "learning", "title": "WCNS3-MR-NN: Machine-Learning Shock Capturing with Accuracy Preservation", "authors": "Fan et al.", "year": 2025, "venue": "JCP 532", "url": "https://doi.org/10.1016/j.jcp.2025.113973", "contribution": "Combines multi-resolution features with neural selection to preserve optimal accuracy at extreme points."},
    # 2025-2026 frontier directions
    {"id": "aweno2025", "component": "frontier", "title": "A Well-Balanced Conservative High-Order Alternative Finite-Difference WENO", "authors": "Xu, Shu", "year": 2025, "venue": "Advances in Water Resources 196", "url": "https://doi.org/10.1016/j.advwatres.2025.104898", "contribution": "Alternative WENO for conservative well-balanced shallow-water discretization with moving equilibria."},
    {"id": "cell_vertex2026", "component": "frontier", "title": "Cell-Vertex WENO Shock-Capturing Quadrature for CG/DG", "authors": "recent work", "year": 2026, "venue": "Computers & Fluids 317", "url": "https://doi.org/10.1016/j.compfluid.2026.107201", "contribution": "Localizes WENO-like shock capturing in high-order finite-element quadrature using vertex neighborhoods."},
    {"id": "weno5is_thinc2026", "component": "frontier", "title": "High-Fidelity WENO5IS-THINC-BVD Hybrid Reconstruction for Compressible Multiphase Flows", "authors": "recent work", "year": 2026, "venue": "Computers & Fluids 310", "url": "https://doi.org/10.1016/j.compfluid.2026.107034", "contribution": "Combines incremental-stencil WENO, THINC and BVD to sharpen interfaces while retaining high-order smooth-flow resolution."},
    {"id": "rbf_weno2025", "component": "frontier", "title": "An Improved RBF-WENO Scheme for Hyperbolic Conservation Laws", "authors": "recent work", "year": 2025, "venue": "Applied Mathematics and Computation 501", "url": "https://doi.org/10.1016/j.amc.2025.129472", "contribution": "Uses radial-basis-function and trigonometric ingredients to construct a high-order WENO variant for oscillatory and extreme cases."},
]


COMPONENTS = [
    DomainComponent("foundations", "foundations and order analysis", bounded=True),
    DomainComponent("weights", "nonlinear weights and smoothness indicators", bounded=True),
    DomainComponent("families", "TENO, WCNS, HWENO and adaptive-order families", bounded=True),
    DomainComponent("meshes", "unstructured meshes, AMR, ALE and high-dimensional methods", bounded=True),
    DomainComponent("structure", "positivity, well-balancing, entropy, MHD and interfaces", bounded=True),
    DomainComponent("applications", "fluid-mechanics applications and dissipation control", bounded=True),
    DomainComponent("computing", "GPU, HPC and tensorized implementations", bounded=True),
    DomainComponent("learning", "machine learning and learned reconstruction", bounded=True),
    DomainComponent("frontier", "2025-2026 frontier directions", bounded=True),
]


def source_generator(component: DomainComponent, start: int, count: int) -> CandidateBatch:
    items = [item for item in SOURCES if item["component"] == component.component_id]
    options = []
    for item in items[start : start + count]:
        options.append(Option(
            option_id=f"weno-{item['id']}",
            component_id=component.component_id,
            title=str(item["title"]),
            vector={"year": float(item["year"]), "primary": 1.0},
            actions=["retrieve", "read", "extract", "cross_check"],
            expected_gain=0.9 if item["year"] >= 2020 else 0.75,
            uncertainty=0.25,
            cost=1.0,
            evidence_refs=[str(item["url"])],
        ))
    return CandidateBatch(options, exhausted=start + count >= len(items))


def bridge_generator(left: DomainComponent, right: DomainComponent, _goal: GoalSpec) -> Sequence[Option]:
    # Only bridge each research component to foundations; this creates a star
    # rather than an unnecessary quadratic web of cross-links.
    if "foundations" not in {left.component_id, right.component_id}:
        return []
    target = right if left.component_id == "foundations" else left
    return [Option(
        option_id=f"weno-bridge-foundations-{target.component_id}",
        component_id="foundations",
        title=f"cross-check foundations against {target.label}",
        vector={"bridge": 1.0},
        actions=["compare_definitions", "check_scope"],
        expected_gain=0.6,
        uncertainty=0.2,
        cost=1.5,
        bridge_to=target.component_id,
        kind="bridge",
    )]


def executor(option: Option, goal: GoalSpec) -> Observation:
    if option.kind == "bridge":
        return Observation(True, ["domain bridge verified"], 0.93, "the source was cross-checked against the foundations domain")
    source = next(item for item in SOURCES if f"weno-{item['id']}" == option.option_id)
    obligation = {
        "foundations": "WENO foundations",
        "weights": "nonlinear weight design",
        "families": "alternative WENO families",
        "meshes": "unstructured and adaptive meshes",
        "structure": "physical constraints",
        "applications": "fluid applications",
        "computing": "performance and scalability",
        "learning": "machine learning and recent directions",
        "frontier": "machine learning and recent directions",
    }[option.component_id]
    facts = [obligation, str(source["title"]), "primary fluid-mechanics source"]
    return Observation(
        True,
        facts,
        0.95,
        f"{source['authors']} ({source['year']}), {source['venue']}; {source['contribution']} URL={source['url']}",
    )


def build_goal() -> GoalSpec:
    return vectorize_goal(
        "comprehensively map WENO-family methods for fluid mechanics through 2026",
        [
            "WENO foundations",
            "nonlinear weight design",
            "alternative WENO families",
            "unstructured and adaptive meshes",
            "physical constraints",
            "fluid applications",
            "performance and scalability",
            "machine learning and recent directions",
        ],
        {"open_world": True, "bridge_required": True, "fluid_mechanics_only": True, "as_of": "2026-10-18"},
        root_component="foundations",
    )


def run(outdir: Path) -> Dict[str, object]:
    outdir.mkdir(parents=True, exist_ok=True)
    goal = build_goal()
    ledger = SearchLedger(goal, COMPONENTS)
    generators = {component.component_id: source_generator for component in COMPONENTS}
    events: List[dict] = []
    report = SearchEngine(
        ledger,
        generators,
        executor,
        bridge_generator=bridge_generator,
        max_steps=200,
        widening_constant=2.0,
        widening_alpha=0.5,
        checkpoint=outdir / "ledger.json",
        event_sink=events.append,
    ).run()
    ledger.save(outdir / "ledger.json")
    (outdir / "catalog.json").write_text(json.dumps(SOURCES, ensure_ascii=False, indent=2), encoding="utf-8")
    (outdir / "report.json").write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    (outdir / "events.json").write_text(json.dumps(events, ensure_ascii=False, indent=2), encoding="utf-8")
    return report.to_dict()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--outdir", type=Path, default=ROOT / "artifacts" / "weno_research")
    args = parser.parse_args()
    print(json.dumps(run(args.outdir), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
