"use client";

import { createContext, useContext } from "react";

import type { ProductIdentity } from "./identity";

// Error pages read the name without loading the document provider or its links.
export const ProductContext = createContext<ProductIdentity | null>(null);
export const useProductIdentity = () => useContext(ProductContext);
