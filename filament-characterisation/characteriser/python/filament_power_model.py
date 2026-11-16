"""
Steady-state 1D thermal/electrical model of a tungsten hairpin filament.

Finds the temperature T(x) along the wire, where x is the distance along the
wire from one weld (x = 0) to the other (x = L), with the tip at x = L/2:

    d/dx( k(T) A dT/dx ) + I^2 rho(T) / A - eps(T) sigma pi d (T^4 - T_env^4) = 0
    T(0) = T(L) = T_post

Every term is a heat flow per metre of wire (W/m). They sum to zero because
the wire is in steady state (no heat is being stored):

    d/dx( k(T) A dT/dx )   Conduction. By Fourier's law, the heat flowing
                           along the wire in the +x direction is
                           Q = -k A dT/dx (W). A short slice gains Q(x) at one
                           face and loses Q(x + dx) at the other, so its net
                           gain per metre is -dQ/dx = d/dx( k A dT/dx ).
                             k(T)  thermal conductivity of tungsten (W/m/K)
                             A     wire cross-sectional area, pi d^2 / 4 (m^2)

    I^2 rho(T) / A         Joule heating. rho / A is the resistance per metre,
                           so I^2 rho / A is the electrical power per metre.
                             I       heating current (A)
                             rho(T)  electrical resistivity of tungsten (Ohm m)

    eps(T) sigma pi d (T^4 - T_env^4)
                           Net radiation loss. pi d is the surface area per
                           metre; the T_env^4 term is radiation absorbed back
                           from surroundings at T_env (a large enclosure).
                             eps(T)  total hemispherical emissivity of tungsten
                             sigma   Stefan-Boltzmann constant (W/m^2/K^4)
                             d       wire diameter (m)

    T(0) = T(L) = T_post   Boundary conditions: both welds are held at the
                           post temperature. The heat conducted into each post
                           is the magnitude of k A dT/dx at that end.

Because rho, k and eps depend on T, and T depends on x, they are effectively
functions of x too (e.g. rho(T(x))). That makes the equation nonlinear, so it
is solved iteratively with finite differences (see solve_temperature_profile).

The script also finds the heating current that brings the peak (tip)
temperature to a target, for several tip and post temperatures.

Material data (all for tungsten):
  - Electrical resistivity: Jones & Langmuir table, as reproduced at
    https://hypertextbook.com/facts/2004/DeannaStewart.shtml
  - Thermal conductivity: Hust-Lankford fit recommended by P. Tolias,
    "Analytical expressions for thermophysical properties of solid and liquid
    tungsten relevant for fusion applications", Nucl. Mater. Energy 13 (2017)
    42, https://arxiv.org/abs/1703.06302 (valid 300-3695 K).
  - Total hemispherical emissivity:
      180-1000 K:  D. P. Verret & K. G. Ramanathan, "Total hemispherical
                   emissivity of tungsten", J. Opt. Soc. Am. 68 (1978) 1167,
                   Table II (electropolished tungsten),
                   https://opg.optica.org/josa/abstract.cfm?uri=josa-68-9-1167
      2000-3400 K: A. Cezairliyan & J. L. McClure, J. Res. NBS 75A (1971) 283,
                   Table 2 (values below 2300 K are their extrapolation),
                   https://nvlpubs.nist.gov/nistpubs/jres/75A/jresv75An4p283_A1b.pdf
      1000-2000 K: no data; linearly interpolated between the two sources.
    A drawn (not electropolished) wire may have a somewhat higher emissivity
    at low temperatures, but radiation there is small anyway.

Tabulated properties are linearly interpolated (numpy.interp) and held at the
end values outside each table, except resistivity below 300 K, which extends
the 300-400 K slope.
"""

from dataclasses import dataclass

import numpy as np
from scipy.linalg import solve_banded

STEFAN_BOLTZMANN = 5.670e-8   # W/m^2/K^4
ROOM_TEMPERATURE_K = 293.15   # 20 degC

# Filament wire dimensions. The diameter is assumed. The length came from
# fitting the model to the measured resistances (96 mOhm at 20 degC, 136 mOhm
# at 0.95 A) with that diameter.
WIRE_DIAMETER_M = 0.125e-3
WIRE_LENGTH_M = 20.0e-3

# ---------------------------------------------------------------------------
# Material properties of tungsten
# ---------------------------------------------------------------------------
# Electrical resistivity, Jones & Langmuir: (temperature K, resistivity uOhm cm)
RESISTIVITY_TABLE = np.array([
    (300, 5.65), (400, 8.06), (500, 10.56), (600, 13.23), (700, 16.09),
    (800, 19.00), (900, 21.94), (1000, 24.93), (1100, 27.94), (1200, 30.98),
    (1300, 34.08), (1400, 37.19), (1500, 40.36), (1600, 43.55), (1700, 46.78),
    (1800, 50.05), (1900, 53.35), (2000, 56.67), (2100, 60.06), (2200, 63.48),
    (2300, 66.91), (2400, 70.39), (2500, 73.91), (2600, 77.49), (2700, 81.04),
    (2800, 84.70), (2900, 88.33), (3000, 92.04), (3100, 95.76), (3200, 99.54),
])
RESISTIVITY_TEMPERATURES_K = RESISTIVITY_TABLE[:, 0]
RESISTIVITIES_OHM_M = RESISTIVITY_TABLE[:, 1] * 1e-8  # uOhm cm -> Ohm m

# Total hemispherical emissivity: (temperature K, emissivity)
EMISSIVITY_TABLE = np.array([
    # Verret & Ramanathan (1978), electropolished tungsten
    (180, 0.0151), (200, 0.0164), (220, 0.0178), (240, 0.0191), (260, 0.0203),
    (280, 0.0216), (300, 0.0228), (400, 0.0286), (440, 0.0305), (480, 0.0330),
    (520, 0.0362), (560, 0.0401), (600, 0.0446), (640, 0.0484), (680, 0.0536),
    (720, 0.0590), (760, 0.0645), (800, 0.0702), (840, 0.0758), (880, 0.0809),
    (920, 0.0865), (960, 0.0926), (1000, 0.0992),
    # Cezairliyan & McClure (1971); 2000-2200 K are their extrapolation
    (2000, 0.318), (2100, 0.321), (2200, 0.324), (2300, 0.326), (2400, 0.329),
    (2500, 0.332), (2600, 0.335), (2700, 0.338), (2800, 0.340), (2900, 0.343),
    (3000, 0.346), (3100, 0.349), (3200, 0.351), (3300, 0.354), (3400, 0.357),
])
EMISSIVITY_TEMPERATURES_K = EMISSIVITY_TABLE[:, 0]
EMISSIVITIES = EMISSIVITY_TABLE[:, 1]


def resistivity(temperature_k):
    """Electrical resistivity (Ohm m)."""
    temperature_k = np.asarray(temperature_k, float)
    slope_300_to_400 = (RESISTIVITIES_OHM_M[1] - RESISTIVITIES_OHM_M[0]) / 100
    below_table = RESISTIVITIES_OHM_M[0] + slope_300_to_400 * (temperature_k - 300)
    in_table = np.interp(temperature_k, RESISTIVITY_TEMPERATURES_K, RESISTIVITIES_OHM_M)
    return np.where(temperature_k < 300, below_table, in_table)


def thermal_conductivity(temperature_k):
    """Thermal conductivity (W/m/K), Tolias (2017) fit, clamped to 300-3695 K."""
    t = np.clip(temperature_k, 300, 3695)
    return (149.441 - 45.466e-3 * t + 13.193e-6 * t**2 - 1.484e-9 * t**3
            + 3.866e6 / t**2)


def emissivity(temperature_k):
    """Total hemispherical emissivity."""
    return np.interp(temperature_k, EMISSIVITY_TEMPERATURES_K, EMISSIVITIES)


def derivative_wrt_temperature(property_function, temperature_k, step_k=0.5):
    """Numerical derivative of a material property with respect to temperature."""
    return (property_function(temperature_k + step_k)
            - property_function(temperature_k - step_k)) / (2 * step_k)


# ---------------------------------------------------------------------------
# Solver
# ---------------------------------------------------------------------------
@dataclass
class FilamentSolution:
    positions_m: np.ndarray      # x along the wire
    temperatures_k: np.ndarray   # T(x)
    resistance_ohm: float        # hot resistance of the wire
    power_w: float               # I^2 R
    radiated_power_w: float
    conducted_power_w: float     # total into both posts

    @property
    def peak_temperature_k(self):
        return self.temperatures_k.max()


def solve_temperature_profile(current_a, wire_diameter_m=WIRE_DIAMETER_M,
                              wire_length_m=WIRE_LENGTH_M,
                              post_temperature_k=ROOM_TEMPERATURE_K,
                              environment_temperature_k=ROOM_TEMPERATURE_K,
                              num_points=801, initial_temperatures_k=None):
    """Steady-state temperature profile for a given heating current."""
    cross_section_area_m2 = np.pi * wire_diameter_m**2 / 4
    circumference_m = np.pi * wire_diameter_m
    positions_m = np.linspace(0, wire_length_m, num_points)
    spacing_m = positions_m[1] - positions_m[0]

    if initial_temperatures_k is None:
        temperatures_k = np.full(num_points, post_temperature_k)
    else:
        temperatures_k = initial_temperatures_k.copy()

    # Newton iteration. Each pass writes the equation at every interior point
    # as a residual (which should be zero), linearises it around the current
    # temperatures, and solves for a correction. Thermal conductivity is held
    # fixed within a pass; the heating and radiation terms are linearised.
    for _ in range(500):
        # Conduction between neighbouring points: k A / dx^2, with k at the
        # average temperature of each pair (W/m/K). Length num_points - 1.
        conduction_coefficients = (
            thermal_conductivity(0.5 * (temperatures_k[1:] + temperatures_k[:-1]))
            * cross_section_area_m2 / spacing_m**2)

        # Joule heating minus radiation at each point (W/m), and its
        # derivative with respect to temperature (W/m/K).
        heat_source_w_per_m = (
            current_a**2 * resistivity(temperatures_k) / cross_section_area_m2
            - emissivity(temperatures_k) * STEFAN_BOLTZMANN * circumference_m
            * (temperatures_k**4 - environment_temperature_k**4))
        heat_source_derivative = (
            current_a**2 * derivative_wrt_temperature(resistivity, temperatures_k)
            / cross_section_area_m2
            - STEFAN_BOLTZMANN * circumference_m
            * (4 * emissivity(temperatures_k) * temperatures_k**3
               + derivative_wrt_temperature(emissivity, temperatures_k)
               * (temperatures_k**4 - environment_temperature_k**4)))

        # Residuals: conduction + heat source at interior points; the boundary
        # conditions T = T_post at the two ends.
        residuals = np.zeros(num_points)
        residuals[1:-1] = (
            conduction_coefficients[1:] * (temperatures_k[2:] - temperatures_k[1:-1])
            - conduction_coefficients[:-1] * (temperatures_k[1:-1] - temperatures_k[:-2])
            + heat_source_w_per_m[1:-1])
        residuals[0] = temperatures_k[0] - post_temperature_k
        residuals[-1] = temperatures_k[-1] - post_temperature_k

        # Jacobian: each point only couples to its two neighbours, so it is
        # tridiagonal. Stored in the banded form scipy's solve_banded expects.
        jacobian_diagonal = np.ones(num_points)
        jacobian_diagonal[1:-1] = (-(conduction_coefficients[1:] + conduction_coefficients[:-1])
                                   + heat_source_derivative[1:-1])
        jacobian_upper = np.zeros(num_points)   # d residual[i] / d T[i+1]
        jacobian_upper[1:-1] = conduction_coefficients[1:]
        jacobian_lower = np.zeros(num_points)   # d residual[i] / d T[i-1]
        jacobian_lower[1:-1] = conduction_coefficients[:-1]
        jacobian_banded = np.zeros((3, num_points))
        jacobian_banded[0, 1:] = jacobian_upper[:-1]
        jacobian_banded[1] = jacobian_diagonal
        jacobian_banded[2, :-1] = jacobian_lower[1:]

        temperature_corrections_k = solve_banded((1, 1), jacobian_banded, -residuals)
        largest_correction_k = np.max(np.abs(temperature_corrections_k))
        # Cap any single change at 200 K per pass for stability.
        damping = min(1.0, 200 / largest_correction_k) if largest_correction_k > 0 else 1.0
        temperatures_k = temperatures_k + damping * temperature_corrections_k
        if largest_correction_k < 1e-6:
            break

    resistance_ohm = np.trapezoid(resistivity(temperatures_k) / cross_section_area_m2,
                                  positions_m)
    radiated_power_w = np.trapezoid(
        emissivity(temperatures_k) * STEFAN_BOLTZMANN * circumference_m
        * (temperatures_k**4 - environment_temperature_k**4), positions_m)
    # Heat into each post = k A dT/dx at that end (one-sided difference).
    conductances_w_per_k = thermal_conductivity(temperatures_k) * cross_section_area_m2
    power_into_first_post_w = (conductances_w_per_k[0]
                               * (temperatures_k[1] - temperatures_k[0]) / spacing_m)
    power_into_second_post_w = (conductances_w_per_k[-1]
                                * (temperatures_k[-2] - temperatures_k[-1]) / spacing_m)

    return FilamentSolution(
        positions_m=positions_m,
        temperatures_k=temperatures_k,
        resistance_ohm=resistance_ohm,
        power_w=current_a**2 * resistance_ohm,
        radiated_power_w=radiated_power_w,
        conducted_power_w=power_into_first_post_w + power_into_second_post_w,
    )


def current_for_tip_temperature(target_tip_temperature_k,
                                wire_diameter_m=WIRE_DIAMETER_M,
                                wire_length_m=WIRE_LENGTH_M,
                                post_temperature_k=ROOM_TEMPERATURE_K):
    """Heating current (A) that brings the peak temperature to the target."""
    # Ramp the current up in 0.1 A steps, reusing each solution as the next
    # initial guess, until the peak temperature passes the target.
    current_a = 0.2
    previous_current_a, previous_solution = None, None
    initial_temperatures_k = None
    while True:
        solution = solve_temperature_profile(current_a, wire_diameter_m, wire_length_m,
                                             post_temperature_k,
                                             initial_temperatures_k=initial_temperatures_k)
        if solution.peak_temperature_k >= target_tip_temperature_k:
            break
        previous_current_a, previous_solution = current_a, solution
        initial_temperatures_k = solution.temperatures_k
        current_a += 0.1

    # Bisect between the last two currents.
    low_current_a, high_current_a = previous_current_a, current_a
    initial_temperatures_k = previous_solution.temperatures_k
    for _ in range(30):
        middle_current_a = (low_current_a + high_current_a) / 2
        solution = solve_temperature_profile(middle_current_a, wire_diameter_m,
                                             wire_length_m, post_temperature_k,
                                             initial_temperatures_k=initial_temperatures_k)
        if solution.peak_temperature_k < target_tip_temperature_k:
            low_current_a = middle_current_a
            initial_temperatures_k = solution.temperatures_k
        else:
            high_current_a = middle_current_a
    solution = solve_temperature_profile(high_current_a, wire_diameter_m, wire_length_m,
                                         post_temperature_k,
                                         initial_temperatures_k=initial_temperatures_k)
    return high_current_a, solution


# ---------------------------------------------------------------------------
# Main: compute the results table
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    cold_resistance_ohm = (resistivity(ROOM_TEMPERATURE_K) * WIRE_LENGTH_M
                           / (np.pi * WIRE_DIAMETER_M**2 / 4))
    print(f"Wire: {WIRE_DIAMETER_M*1e3:.3f} mm diameter, {WIRE_LENGTH_M*1e3:.1f} mm long, "
          f"{cold_resistance_ohm*1e3:.1f} mOhm at 20 degC\n")
    print(f"{'post (C)':>8} {'tip (K)':>8} {'I (A)':>6} {'R (Ohm)':>8} "
          f"{'V (V)':>6} {'P (W)':>6} {'rad (W)':>8} {'posts (W)':>9}")
    post_temperatures_c = [20, 50, 100, 200, 500]
    tip_temperatures_k = [2600, 2700, 2800]
    for post_temperature_c in post_temperatures_c:
        for target_tip_temperature_k in tip_temperatures_k:
            current_a, solution = current_for_tip_temperature(
                target_tip_temperature_k,
                post_temperature_k=post_temperature_c + 273.15)
            print(f"{post_temperature_c:8d} {target_tip_temperature_k:8d} {current_a:6.2f} "
                  f"{solution.resistance_ohm:8.2f} {current_a*solution.resistance_ohm:6.2f} "
                  f"{solution.power_w:6.1f} {solution.radiated_power_w:8.1f} "
                  f"{solution.conducted_power_w:9.2f}")
