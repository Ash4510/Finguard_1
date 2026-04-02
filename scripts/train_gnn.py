import os
import json
import sqlite3
import pandas as pd
import numpy as np
import networkx as nx
import torch
import torch.nn as nn
import torch.nn.functional as F
import torch.optim as optim

print("=" * 50)
print("FinGuard — Dynamic GNN Embedding Generator")
print("=" * 50)

# ── 1. Load Data ──
conn = sqlite3.connect("data/finguard.db")
df = pd.read_sql_query("SELECT * FROM transactions", conn)
conn.close()

# ── 2. Build Graph ──
# We want a bipartite-like graph or just a general graph
# Users and Merchants are nodes. Edges are transactions.
G = nx.Graph()

for _, row in df.iterrows():
    u = f"user_{int(row['user_id'])}"
    m = f"merchant_{row['merchant']}"
    is_fraud = int(row['is_fraud'])
    
    if not G.has_node(u):
        G.add_node(u, type='user')
    if not G.has_node(m):
        G.add_node(m, type='merchant')
        
    if G.has_edge(u, m):
        G[u][m]['weight'] += 1
        G[u][m]['fraud'] += is_fraud
    else:
        G.add_edge(u, m, weight=1, fraud=is_fraud)

print(f"✅ Graph built: {G.number_of_nodes()} nodes, {G.number_of_edges()} edges")

# Compute node labels: 1 if involved in fraud, 0 otherwise
node_labels = {}
for n in G.nodes():
    label = 0
    for neighbor in G.neighbors(n):
        if G[n][neighbor]['fraud'] > 0:
            label = 1
            break
    node_labels[n] = label

# ── 3. Create Adjacency Matrix & Features ──
node_list = list(G.nodes())
node_to_idx = {n: i for i, n in enumerate(node_list)}
num_nodes = len(node_list)

# Initial features: just one-hot (identity) or basic degree features
A = nx.adjacency_matrix(G, nodelist=node_list).todense()
A = np.array(A, dtype=np.float32)

# Self-loops
A = A + np.eye(num_nodes)

# Degree matrix
D = np.sum(A, axis=1)
D_inv_sqrt = np.power(D, -0.5).flatten()
D_inv_sqrt[np.isinf(D_inv_sqrt)] = 0.0
D_mat_inv_sqrt = np.diag(D_inv_sqrt)

# Normalized adjacency: D^(-1/2) * A * D^(-1/2)
A_norm = D_mat_inv_sqrt.dot(A).dot(D_mat_inv_sqrt)
A_tensor = torch.FloatTensor(A_norm)

# Node features: identity matrix (works for small graphs)
# Or for generalization, constant/random features. Identity is fine here since graph is small.
X_tensor = torch.eye(num_nodes)

# Labels
y = np.array([node_labels[n] for n in node_list])
y_tensor = torch.LongTensor(y)

# ── 4. GCN Model ──
class SimpleGCN(nn.Module):
    def __init__(self, in_dim, hidden_dim, out_dim):
        super().__init__()
        self.W1 = nn.Parameter(torch.randn(in_dim, hidden_dim) * 0.1)
        self.b1 = nn.Parameter(torch.zeros(hidden_dim))
        self.W2 = nn.Parameter(torch.randn(hidden_dim, out_dim) * 0.1)
        self.b2 = nn.Parameter(torch.zeros(out_dim))
        
    def forward(self, x, adj):
        # Layer 1
        h1 = torch.mm(adj, x)
        h1 = torch.mm(h1, self.W1) + self.b1
        h1 = F.relu(h1)
        
        # Layer 2
        h2 = torch.mm(adj, h1)
        h2 = torch.mm(h2, self.W2) + self.b2
        
        # We also want to return the hidden representation (emb)
        return h2, h1

model = SimpleGCN(in_dim=num_nodes, hidden_dim=4, out_dim=2)  # hidden=4 for embeddings
optimizer = optim.Adam(model.parameters(), lr=0.01, weight_decay=1e-4)
criterion = nn.CrossEntropyLoss()

# ── 5. Train GCN ──
epochs = 200
print("\n🔄 Training GCN...")
for epoch in range(epochs):
    model.train()
    optimizer.zero_grad()
    
    out, emb = model(X_tensor, A_tensor)
    loss = criterion(out, y_tensor)
    
    loss.backward()
    optimizer.step()
    
    if (epoch+1) % 50 == 0:
        with torch.no_grad():
            preds = torch.argmax(out, dim=1)
            acc = (preds == y_tensor).float().mean().item()
            print(f"   Epoch {epoch+1:03d} | Loss: {loss.item():.4f} | Acc: {acc:.4f}")

# ── 6. Extract Embeddings ──
model.eval()
with torch.no_grad():
    _, embeddings = model(X_tensor, A_tensor)
    
embeddings_np = embeddings.numpy()

# Save embeddings map
gnn_embeddings = {}
for i, node in enumerate(node_list):
    gnn_embeddings[node] = embeddings_np[i].tolist()

os.makedirs("models", exist_ok=True)
with open("models/gnn_embeddings.json", "w") as f:
    json.dump(gnn_embeddings, f, indent=2)

print(f"\n✅ GNN Embeddings saved for {len(gnn_embeddings)} nodes -> models/gnn_embeddings.json")
