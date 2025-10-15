import sys
import json
import math
import time
import random
import hashlib
import multiprocessing as mp
from itertools import combinations
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as MplPolygon, Circle as MplCircle
from shapely.geometry import Polygon, MultiPolygon, Point, LineString, box
from shapely import affinity
from shapely.ops import unary_union
from shapely.prepared import prep
from rtree import index

def geom_of(p):
    if isinstance(p, tuple) and len(p) >= 1:
        return p[0]
    return p

def tid_of(p):
    if isinstance(p, tuple) and len(p) >= 2:
        return p[1]
    return None

class PieceTemplate:
    def __init__(self, geom, tid=None):
        self.geom = geom
        self.area = geom.area
        self.tid = tid if tid is not None else hashlib.sha1(geom.wkb).hexdigest()[:8]
        self._rot_cache = {}        
        self._buffer_cache = {}     

    def rotated(self, angle):
        if angle in self._rot_cache:
            return self._rot_cache[angle]
        r = affinity.rotate(self.geom, angle, origin='center')
        self._rot_cache[angle] = r
        return r

    def buffered(self, buffer_size):
        key = float(buffer_size)
        if key in self._buffer_cache:
            return self._buffer_cache[key]
        b = self.geom.buffer(buffer_size)
        self._buffer_cache[key] = b
        return b

class OccupancyIndex:
    def __init__(self):
        self.idx = index.Index()
        self.items = {}           
        self._next_id = 0
    def insert(self, buffered_geom):
        _id = self._next_id
        self._next_id += 1
        self.items[_id] = buffered_geom
        self.idx.insert(_id, buffered_geom.bounds)
        return _id
    def query_intersecting_ids(self, geom_bounds):
        return list(self.idx.intersection(geom_bounds))
    def get_geom(self, _id):
        return self.items[_id]
def free_space_polygon(lamina, placed_pieces, buffer_size):
    placed = [geom_of(p).buffer(buffer_size) for p in placed_pieces] if placed_pieces else []
    if not placed:
        return lamina
    placed_union_buffered = unary_union(placed)
    if placed_union_buffered.is_empty:
        return lamina
    return lamina.difference(placed_union_buffered)






def find_gaps_and_anchors(lamina, placed_pieces, buffer_size):
    anchor_points = set()
    free_space = free_space_polygon(lamina, placed_pieces, buffer_size)
    
    if free_space.is_empty:
        return []
    
    if free_space.geom_type == "Polygon":
        free_space = MultiPolygon([free_space])
        
    largest_free_poly = max(free_space.geoms, key=lambda p: p.area, default=None)
    
    if largest_free_poly:
        anchor_points.update(largest_free_poly.exterior.coords)
        largest_center = largest_free_poly.centroid
    else:
        largest_center = lamina.centroid

    for p in placed_pieces:
        g = geom_of(p)
        if isinstance(g, Polygon):
            anchor_points.update(g.exterior.coords)
        elif isinstance(g, Point):
            anchor_points.add((g.x, g.y))

    sorted_anchors = sorted(list(anchor_points), 
                            key=lambda p: Point(p).distance(largest_center))
    
    return sorted_anchors






def find_neighbors_with_rtree(placed_pieces):
    idx = index.Index()
    for i, p in enumerate(placed_pieces):
        g = geom_of(p)
        if g.geom_type in ['Polygon', 'MultiPolygon', 'Point']:
            idx.insert(i, g.bounds)
    return idx

def calculate_edge_cohesion_rtree(solution, buffer_size):
    cohesion_score = 0.0
    rtree_idx = find_neighbors_with_rtree(solution)
    for i, p1 in enumerate(solution):
        g1 = geom_of(p1)
        if not isinstance(g1, Polygon):
            continue
        possible_neighbors_indices = list(rtree_idx.intersection(g1.buffer(buffer_size * 2).bounds))
        for j in possible_neighbors_indices:
            if i == j:
                continue
            p2 = solution[j]
            g2 = geom_of(p2)
            if not isinstance(g2, Polygon):
                continue
            touching_line = g1.exterior.intersection(g2.exterior)
            if touching_line.is_empty:
                continue
            if touching_line.geom_type == 'LineString':
                cohesion_score += touching_line.length
            elif touching_line.geom_type == 'MultiLineString':
                cohesion_score += sum(line.length for line in touching_line.geoms)
    return cohesion_score

def calculate_perimeter_penalty(free_space, lamina_area):
    if free_space.is_empty:
        return 0
    total_perimeter = 0
    if free_space.geom_type == 'Polygon':
        total_perimeter += free_space.exterior.length
    elif free_space.geom_type == 'MultiPolygon':
        for poly in free_space.geoms:
            total_perimeter += poly.exterior.length
    return (total_perimeter / math.sqrt(lamina_area)) * 10

def advanced_score(solution, lamina, buffer_size):
    if not solution:
        return float('inf')

    geoms = [geom_of(p) for p in solution]
    if len(geoms) == 1:
        union = geoms[0]
        minx, miny, maxx, maxy = geoms[0].bounds
    else:
        union = unary_union(geoms)
        minx, miny, maxx, maxy = union.bounds

    bbox_area = (maxx - minx) * (maxy - miny)
    used_area = sum(g.area for g in geoms)
    compactness_score = bbox_area / (used_area if used_area > 0 else 1)

    free_space = free_space_polygon(lamina, solution, buffer_size)
    fragmentation_penalty = 0
    max_rectangularity_reward = 0
    total_irregularity_penalty = 0
    perimeter_penalty = calculate_perimeter_penalty(free_space, lamina.area)

    if not free_space.is_empty:
        if free_space.geom_type == 'Polygon':
            free_space = MultiPolygon([free_space])

        total_free_area = sum(p.area for p in free_space.geoms)
        fragmentation_penalty = len(free_space.geoms) * (total_free_area / lamina.area) * 5.0

        largest_free_poly = max(free_space.geoms, key=lambda p: p.area, default=None)
        if largest_free_poly and not largest_free_poly.is_empty:
            minx2, miny2, maxx2, maxy2 = largest_free_poly.bounds
            waste_bbox_area = (maxx2 - minx2) * (maxy2 - miny2)
            if waste_bbox_area > 0:
                rectangularity = largest_free_poly.area / waste_bbox_area
                max_rectangularity_reward = rectangularity * (largest_free_poly.area / lamina.area) * 100.0

            convex_hull = largest_free_poly.convex_hull
            if not convex_hull.is_empty and convex_hull.area > 0:
                convexity_index = largest_free_poly.area / convex_hull.area
                total_irregularity_penalty = (1 - convexity_index) * (largest_free_poly.area / lamina.area) * 50.0

    edge_cohesion_reward = calculate_edge_cohesion_rtree(solution, buffer_size) / lamina.area

    return compactness_score + fragmentation_penalty + total_irregularity_penalty + perimeter_penalty - max_rectangularity_reward - edge_cohesion_reward * 100.0
def check_valid_placement_fast(lamina_prepped, lamina_bounds, candidate_geom,
                               occupancy_index: OccupancyIndex, buffer_size):
    minx, miny, maxx, maxy = candidate_geom.bounds
    lminx, lminy, lmaxx, lmaxy = lamina_bounds
    if minx < lminx - 1e-9 or miny < lminy - 1e-9 or maxx > lmaxx + 1e-9 or maxy > lmaxy + 1e-9:
        return False

    if not lamina_prepped.contains(candidate_geom):
        return False
    buffered_bounds = candidate_geom.buffer(buffer_size).bounds
    candidate_ids = occupancy_index.query_intersecting_ids(buffered_bounds)
    if not candidate_ids:
        return True

    for cid in candidate_ids:
        buffered = occupancy_index.get_geom(cid)
        if buffered.intersects(candidate_geom):
            return False

    return True


def find_valid_placement_center_out(lamina, piece_template: PieceTemplate, placed_pieces, buffer_size,
                                 lamina_prepped=None, lamina_bounds=None, occupancy_index: OccupancyIndex=None):
    angles = list(range(0, 360, 45))
    
    if lamina_prepped is None:
        lamina_prepped = prep(lamina)
    if lamina_bounds is None:
        lamina_bounds = lamina.bounds
    if occupancy_index is None:
        occupancy_index = OccupancyIndex()
        for gp in placed_pieces:
            occupancy_index.insert(geom_of(gp).buffer(buffer_size))
            
    # Obtener y ordenar los puntos de anclaje por proximidad al espacio libre más grande
    nodes = find_gaps_and_anchors(lamina, placed_pieces, buffer_size)
    
    # Optimización: si la pieza es más grande que el espacio libre más grande, no la intentes
    free_space = free_space_polygon(lamina, placed_pieces, buffer_size)
    if not free_space.is_empty and free_space.geom_type == "MultiPolygon":
        largest_free_area = max(p.area for p in free_space.geoms)
        if piece_template.area > largest_free_area:
            return None

    for angle in angles:
        rotated_piece = piece_template.rotated(angle)
        for anchor_x, anchor_y in nodes:
            piece_bounds = rotated_piece.bounds
            translated_piece = affinity.translate(
                rotated_piece,
                xoff=anchor_x - piece_bounds[0],
                yoff=anchor_y - piece_bounds[1]
            )
            
            if not check_valid_placement_fast(lamina_prepped, lamina_bounds, translated_piece, occupancy_index, buffer_size):
                continue
            
            candidate = translated_piece
            for dx, dy in [(-1, 0), (0, -1), (1, 0), (0, 1)]:
                while True:
                    moved = affinity.translate(candidate, xoff=dx, yoff=dy)
                    if not check_valid_placement_fast(lamina_prepped, lamina_bounds, moved, occupancy_index, buffer_size):
                        break
                    candidate = moved

            if check_valid_placement_fast(lamina_prepped, lamina_bounds, candidate, occupancy_index, buffer_size):
                return (candidate, piece_template.tid)
    return None


def visualize_cutting_plan(lamina, placed_pieces, buffer_size):
    fig, ax = plt.subplots(figsize=(12, 6))
    lamina_patch = MplPolygon(list(lamina.exterior.coords), closed=True, edgecolor='black', facecolor='lightgray', linewidth=2)
    ax.add_patch(lamina_patch)
    free_space = free_space_polygon(lamina, placed_pieces, buffer_size)
    if not free_space.is_empty:
        if free_space.geom_type == 'Polygon':
            free_space = MultiPolygon([free_space])
        for i, poly in enumerate(free_space.geoms):
            patch = MplPolygon(list(poly.exterior.coords), closed=True, edgecolor='purple', facecolor='purple', alpha=0.3)
            ax.add_patch(patch)
            x_centroid, y_centroid = poly.centroid.coords[0]
            ax.text(x_centroid, y_centroid, f'Sobrante {i+1}', ha='center', va='center', fontsize=6, color='black')
    for i, placed in enumerate(placed_pieces):
        piece = geom_of(placed)
        if isinstance(piece, Polygon):
            patch = MplPolygon(list(piece.exterior.coords), closed=True, edgecolor='blue', facecolor='cyan', alpha=0.7)
            buffer_patch = MplPolygon(list(piece.buffer(buffer_size).exterior.coords), closed=True, edgecolor='red', facecolor='none', linestyle='--', linewidth=0.5)
            ax.add_patch(patch)
            ax.add_patch(buffer_patch)
            x_centroid, y_centroid = piece.centroid.coords[0]
            ax.text(x_centroid, y_centroid, f'{i+1}', ha='center', va='center', fontsize=8, color='black')
        elif isinstance(piece, Point):
            radius = math.sqrt(piece.area / math.pi)
            patch = MplCircle((piece.x, piece.y), radius=radius, edgecolor='blue', facecolor='cyan', alpha=0.7)
            buffer_patch = MplCircle((piece.x, piece.y), radius=radius + buffer_size, edgecolor='red', facecolor='none', linestyle='--', linewidth=0.5)
            ax.add_patch(patch)
            ax.add_patch(buffer_patch)
            ax.text(piece.x, piece.y, f'{i+1}', ha='center', va='center', fontsize=8, color='black')

    ax.set_aspect('equal', adjustable='box')
    plt.xlim(lamina.bounds[0] - 10, lamina.bounds[2] + 10)
    plt.ylim(lamina.bounds[1] - 10, lamina.bounds[3] + 10)
    plt.title(f"Plan de corte optimizado ({len(placed_pieces)} piezas colocadas)")
    plt.xlabel("Ancho (mm)")
    plt.ylabel("Alto (mm)")
    plt.grid(True, linestyle='--', alpha=0.6)
    plt.show()

def evaluate_fitness(solution, lamina, buffer_size):
    score = advanced_score(solution, lamina, buffer_size)
    piece_penalty = (1 - (len(solution) / 12)) * 1000
    final_score = score + piece_penalty
    return 1.0 / (final_score + 1e-6)

def evaluate_fitness_wrapper(args):
    individual, lamina, buffer_size = args
    return evaluate_fitness(individual, lamina, buffer_size)

def evaluate_population_parallel(population, lamina, buffer_size, processes=None):
     if processes is None:
        processes = min(6, max(1, mp.cpu_count() - 1))
        with mp.Pool(processes) as pool:
            results = pool.map(evaluate_fitness_wrapper, [(ind, lamina, buffer_size) for ind in population])
        return results

def create_initial_population(lamina, all_templates, buffer_size, population_size=200):
    population = []
    ordered_templates = sorted(all_templates, key=lambda t: t.area, reverse=True)

    for _ in range(population_size):
        individual = []
        occupancy = OccupancyIndex()
        lamina_prepped = prep(lamina)
        lamina_bounds = lamina.bounds
        shuffled = ordered_templates.copy()
        random.shuffle(shuffled)
        for tmpl in shuffled:
            placed = find_valid_placement_center_out(lamina, tmpl, individual, buffer_size,
                                                     lamina_prepped=lamina_prepped, lamina_bounds=lamina_bounds, occupancy_index=occupancy)
            if placed:
                geom, tid = placed
                individual.append((geom, tid))
                occupancy.insert(geom.buffer(buffer_size))
        population.append(individual)
    return population

def select_parents(population, fitness_scores):
    total_fitness = sum(fitness_scores)
    if total_fitness == 0:
        return random.choice(population), random.choice(population)
    probabilities = [f / total_fitness for f in fitness_scores]
    parent1 = random.choices(population, weights=probabilities, k=1)[0]
    parent2 = random.choices(population, weights=probabilities, k=1)[0]
    return parent1, parent2

def crossover(parent1, parent2, lamina, buffer_size):
    if not parent1 or not parent2:
        return []

    split_point = random.randint(1, min(len(parent1), len(parent2)))
    child = []
    child.extend(parent1[:split_point])

    parent1_tids = set(tid_of(p) for p in parent1)
    pieces_from_parent2 = [p for p in parent2 if tid_of(p) not in parent1_tids]
    pieces_from_parent2.sort(key=lambda p: geom_of(p).area, reverse=True)

    occupancy = OccupancyIndex()
    lamina_prepped = prep(lamina)
    lamina_bounds = lamina.bounds
    for p in child:
        occupancy.insert(geom_of(p).buffer(buffer_size))
    for piece in pieces_from_parent2:
        base_geom = geom_of(piece)
        tmpl = PieceTemplate(base_geom, tid_of(piece) or hashlib.sha1(base_geom.wkb).hexdigest()[:8])
        placed = find_valid_placement_center_out(lamina, tmpl, child, buffer_size,
                                                 lamina_prepped=lamina_prepped, lamina_bounds=lamina_bounds, occupancy_index=occupancy)
        if placed:
            geom, tid = placed
            child.append((geom, tid))
            occupancy.insert(geom.buffer(buffer_size))
    return child

def mutate(individual, lamina, buffer_size, mutation_rate=0.1): 
    if not individual:
        return []
    if random.random() >= mutation_rate:
        return individual.copy()

    new_individual = individual.copy()
    num_to_mutate = random.choice([1, 2])
    if len(new_individual) < num_to_mutate:
        num_to_mutate = len(new_individual)

    pieces_to_rearrange = random.sample(new_individual, num_to_mutate)
    individual_remaining = [p for p in new_individual if p not in pieces_to_rearrange]

    lamina_prepped = prep(lamina)
    lamina_bounds = lamina.bounds
    occupancy = OccupancyIndex()
    for p in individual_remaining:
        occupancy.insert(geom_of(p).buffer(buffer_size))

    random.shuffle(pieces_to_rearrange)
    for piece in pieces_to_rearrange:
        base_geom = geom_of(piece)
        tmpl = PieceTemplate(base_geom, tid_of(piece) or hashlib.sha1(base_geom.wkb).hexdigest()[:8])
        placed = find_valid_placement_center_out(lamina, tmpl, individual_remaining, buffer_size,
                                                 lamina_prepped=lamina_prepped, lamina_bounds=lamina_bounds, occupancy_index=occupancy)
        if placed:
            geom, tid = placed
            individual_remaining.append((geom, tid))
            occupancy.insert(geom.buffer(buffer_size))

    return individual_remaining
def genetic_algorithm_optimizer(lamina, pieces_data, buffer_size=5, population_size=200, generations=100,
                                processes=None, early_stop_patience=20):
    all_templates = []
    for piece_data in pieces_data:
        for i in range(piece_data['quantity']):
            tmpl = PieceTemplate(piece_data['shape'], tid=hashlib.sha1((piece_data['shape'].wkb + str(i).encode())).hexdigest()[:8])
            all_templates.append(tmpl)

    population = create_initial_population(lamina, all_templates, buffer_size, population_size)
    fitness_scores = evaluate_population_parallel(population, lamina, buffer_size, processes=processes)
    best_idx = int(np.argmax(fitness_scores))
    best_solution = population[best_idx]
    best_score = fitness_scores[best_idx]

    print(f"Generación 0: Población inicial ({population_size}) - Mejor aptitud = {best_score:.6f}")

    start_time = time.time()
    no_improve_counter = 0

    for gen in range(1, generations + 1):
        fitness_scores = evaluate_population_parallel(population, lamina, buffer_size, processes=processes)

        new_population = []
        elite_count = max(1, int(population_size * 0.1))
        elite_indices = np.argsort(fitness_scores)[-elite_count:]
        for i in elite_indices:
            new_population.append(population[i])

        while len(new_population) < population_size:
            parent1, parent2 = select_parents(population, fitness_scores)
            child = crossover(parent1, parent2, lamina, buffer_size)
            mutated_child = mutate(child, lamina, buffer_size)
            if mutated_child:
                new_population.append(mutated_child)
            if len(new_population) >= population_size:
                break

        population = new_population
        fitness_scores = evaluate_population_parallel(population, lamina, buffer_size, processes=processes)
        current_best_idx = int(np.argmax(fitness_scores))
        current_best_score = fitness_scores[current_best_idx]
        current_best = population[current_best_idx]

        if current_best_score > best_score + 1e-12:
            best_score = current_best_score
            best_solution = current_best
            no_improve_counter = 0
        else:
            no_improve_counter += 1

        print(f"Generación {gen}: Mejor aptitud generación = {current_best_score:.6f}, Mejor global = {best_score:.6f}, Piezas colocadas: {len(best_solution)}")

        if early_stop_patience and no_improve_counter >= early_stop_patience:
            print(f"No hubo mejora en {early_stop_patience} generaciones. Early stopping en generación {gen}.")
            break

    end_time = time.time()
    total_pieces = sum(p['quantity'] for p in pieces_data)
    final_unplaced_count = total_pieces - len(best_solution)

    return {
        "lamina": lamina,
        "placed": best_solution,
        "unplaced_count": final_unplaced_count,
        "runtime": end_time - start_time
    }
def get_example_shapes():
    lamina = Polygon([(0, 0), (1000, 0), (1000, 500), (0, 500)])
    piece_a = Polygon([(0, 0), (200, 0), (200, 250), (0, 250)])
    piece_b = Polygon([(0, 0), (150, 0), (150, 200), (100, 250), (0, 200)])

    pieces = [
        {"shape": piece_a, "quantity": 2},
        {"shape": piece_b, "quantity": 3},

    ]
    return lamina, pieces

if __name__ == "__main__":
    lamina_shape, pieces_to_cut = get_example_shapes()
    print("Iniciando la optimización con Algoritmo Genético")

    results = genetic_algorithm_optimizer(lamina_shape, pieces_to_cut, buffer_size=5,
                                          population_size=40, generations=10, processes=None, early_stop_patience=20)

    def serialize_piece(p):
        g = geom_of(p)
        if isinstance(g, Polygon):
            return {"type": "Polygon", "coords": list(g.exterior.coords), "template_id": tid_of(p)}
        elif isinstance(g, Point):
            return {"type": "Point", "coords": [g.x, g.y], "radius": math.sqrt(g.area / math.pi), "template_id": tid_of(p)}
        elif isinstance(g, MultiPolygon):
            return {"type": "MultiPolygon", "coords": [list(poly.exterior.coords) for poly in g.geoms], "template_id": tid_of(p)}
        return None

    json_results = {
        "lamina": list(results["lamina"].exterior.coords),
        "placed": [serialize_piece(p) for p in results['placed']],
        "unplaced_count": results['unplaced_count']
    }

    print("\n--- Resultados de la optimización ---")
    print(f"Lámina (dimensiones): {lamina_shape.bounds}")
    print(f"Piezas colocadas: {len(results['placed'])}")
    print(f"Piezas que no caben: {results['unplaced_count']}")
    print(f"Tiempo de ejecución: {results['runtime']:.2f} segundos")

    with open('cutting_plan_results.json', 'w') as f:
        json.dump(json_results, f, indent=4)
    print("\nResultados guardados en 'cutting_plan_results.json'")

    if results['placed']:
        visualize_cutting_plan(lamina_shape, results['placed'], buffer_size=5)
    else:
        print("\nNo se pudo colocar ninguna pieza para visualizar.")
