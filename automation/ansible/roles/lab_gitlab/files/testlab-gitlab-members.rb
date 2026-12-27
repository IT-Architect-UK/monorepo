# frozen_string_literal: true

# =============================================================================
# testlab-gitlab-members — keep GitLab group members in step with AD groups
# =============================================================================
# The free edition of GitLab signs people in with AD but does not read their
# AD groups. This does, from the list in /etc/testlab/gitlab-members.json:
#
#   - someone in a listed AD group gets an account (before they first sign in)
#     and the listed access to the matching GitLab group
#   - someone who has left the AD group, or whose AD account is disabled,
#     loses that access; with no group left, their account is blocked
#
# Only accounts that come from AD are touched, so local administrators stay.
# If AD cannot be read, or a listed AD group is missing, nothing is changed.
#
# It also notes when the lab code was last copied from GitHub, in a file for
# monitoring: only GitLab itself knows, without a token that can look.
#
# Uses GitLab's own AD connection (gitlab.rb), so no password is needed here.
# Run by testlab-gitlab-members.timer with:  gitlab-rails runner <file>
# Prints one line of JSON: { "members": n, "changes": [...] }.
# =============================================================================

require 'json'
require 'tempfile'

PROVIDER = 'ldapmain'
ACCOUNT_DISABLED = 2 # bit in userAccountControl

config = JSON.parse(File.read('/etc/testlab/gitlab-members.json'))
admin = User.admins.order(:id).first
changes = []

# ── Last copy from GitHub ────────────────────────────────────────────────────
# Written beside the old one and moved over it, so it is never half there.
copied_at = Project.find_by_full_path(config['copy_project'])&.ci_pipelines&.success&.maximum(:finished_at)
if copied_at
  status = Tempfile.create('copy-status', File.dirname(config['copy_status']))
  status.write(JSON.generate(copied_at: copied_at.to_i))
  status.chmod(0o644)
  status.close
  File.rename(status.path, config['copy_status'])
end

# ── Read AD first, all of it ─────────────────────────────────────────────────
wanted = {} # GitLab group path => { person's DN => person }
Gitlab::Auth::Ldap::Adapter.open(PROVIDER) do |adapter|
  base = adapter.config.base
  attributes = Gitlab::Auth::Ldap::Person.ldap_attributes(adapter.config) + ['userAccountControl']
  # GitLab treats a refused search as "nobody found", which here would take
  # everyone's access away: stop instead.
  search = lambda do |filter, wanted_attributes|
    entries = adapter.ldap_search(base: base, filter: filter, attributes: wanted_attributes)
    answer = adapter.ldap.get_operation_result
    abort("AD could not be searched: #{answer.message}. Nothing was changed.") unless answer.code.zero?
    entries
  end

  config['groups'].each do |mapping|
    name = Net::LDAP::Filter.eq('sAMAccountName', mapping['ad_group'])
    group = search.call(name & Net::LDAP::Filter.eq('objectClass', 'group'), ['dn']).first
    abort("AD group #{mapping['ad_group']} was not found. Nothing was changed.") unless group

    in_group = Net::LDAP::Filter.equals('memberOf', group.dn) & Net::LDAP::Filter.eq('objectClass', 'user')
    enabled = search.call(in_group, attributes).reject { |entry| (entry[:useraccountcontrol].first.to_i & ACCOUNT_DISABLED) != 0 }
    people = enabled.map { |entry| Gitlab::Auth::Ldap::Person.new(entry, PROVIDER) }
    wanted[mapping['gitlab_group']] = people.to_h { |person| [person.dn, person] }
  end
end

# ── Accounts ─────────────────────────────────────────────────────────────────
people = wanted.values.reduce({}, :merge)
accounts = people.to_h do |dn, person|
  user = Identity.with_extern_uid(PROVIDER, dn).first&.user
  unless user
    password = User.random_password
    user = User.find_by_username(person.username)
    abort("GitLab already has a different account called #{person.username}.") if user

    result = Users::CreateService.new(admin,
      username: person.username, name: person.name, email: person.email&.first, skip_confirmation: true,
      password: password, password_confirmation: password, password_automatically_set: true,
      extern_uid: dn, provider: PROVIDER, organization_id: admin.organization_id).execute
    abort("Could not create #{person.username}: #{result.message}") unless result.success?

    user = result.payload[:user]
    changes << "created #{person.username}"
  end
  if user.ldap_blocked?
    user.activate!
    changes << "unblocked #{user.username}"
  end
  [dn, user]
end

# ── Group members ────────────────────────────────────────────────────────────
config['groups'].each do |mapping|
  group = Group.find_by_full_path(mapping['gitlab_group'])
  abort("GitLab group #{mapping['gitlab_group']} was not found.") unless group

  members = accounts.values_at(*wanted[mapping['gitlab_group']].keys)
  members.each do |user|
    member = group.members.find_by(user_id: user.id)
    next if member&.access_level == mapping['access_level']

    group.add_member(user, mapping['access_level'], current_user: admin)
    unless group.members.exists?(user_id: user.id, access_level: mapping['access_level'])
      abort("Could not add #{user.username} to #{group.full_path}.")
    end

    changes << "added #{user.username} to #{group.full_path}"
  end

  group.members.where.not(user_id: members.map(&:id)).find_each do |member|
    next unless member.user&.identities&.exists?(provider: PROVIDER)

    Members::DestroyService.new(member, current_user: admin).execute
    changes << "removed #{member.user.username} from #{group.full_path}"
  end
end

# ── Accounts with no group left ──────────────────────────────────────────────
User.active.joins(:identities).where(identities: { provider: PROVIDER })
  .where.not(id: accounts.values.map(&:id)).find_each do |user|
  user.ldap_block!
  changes << "blocked #{user.username}"
end

puts JSON.generate(members: accounts.size, changes: changes)
