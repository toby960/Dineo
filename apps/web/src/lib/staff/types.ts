export interface Membership {
  location_id: string | null;
  roles: string[];
}

export interface Me {
  user_id: string;
  tenant_id: string;
  email: string;
  display_name: string;
  memberships: Membership[];
  permissions_by_location: Record<string, string[]>;
  must_change_password: boolean;
}

export interface Location {
  id: string;
  tenant_id: string;
  name: string;
  status: string;
  created_at: string;
}
