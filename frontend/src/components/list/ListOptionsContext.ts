/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { createContext } from "react";

/** Controls inside a mobile list sheet can stay inline or hand off to another dialog. */
export const ListOptionsContext = createContext<(() => void) | null>(null);
