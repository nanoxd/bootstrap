require "json"

module Recovery
  def self.apply(bundle, group)
    data = IO.popen(["/usr/bin/python3", "-IB", File.join(__dir__, "recovery.py"), group], &:read)
    raise "Cannot load recovery declarations" unless $?.success?
    formulae, casks, apps = JSON.parse(data)
    formulae.each { |name| bundle.brew name }
    casks.each { |name| bundle.cask name }
    apps.each do |id, (name, guard)|
      bundle.mas name, id: Integer(id) unless guard && File.directory?(guard)
    end
  end
end
